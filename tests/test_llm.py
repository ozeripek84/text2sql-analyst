"""Both providers against a fake connection: real client libraries, no network, no key."""

import json

import anthropic
import httpx2
import openai
import pytest

from text2sql import config, llm


@pytest.fixture
def connect(monkeypatch):
    def make(provider, model, status, body):
        requests = []

        def answer(request):
            sent = json.loads(request.content)
            requests.append((request.url.path, sent))
            return httpx2.Response(status(sent) if callable(status) else status, json=body)

        http = httpx2.Client(transport=httpx2.MockTransport(answer))
        monkeypatch.setattr(config, "LLM_PROVIDER", provider)
        monkeypatch.setattr(config, "LLM_MODEL", model)
        if provider == "anthropic":
            client = anthropic.Anthropic(api_key="test", http_client=http, max_retries=0)
            monkeypatch.setattr(llm, "_anthropic_client", lambda: client)
        else:
            client = openai.OpenAI(
                api_key="test", base_url="http://test/v1", http_client=http, max_retries=0
            )
            monkeypatch.setattr(llm, "_openai_client", lambda: client)
        return requests

    return make


def claude_message(stop_reason="end_turn"):
    return {
        "id": "msg_1",
        "type": "message",
        "role": "assistant",
        "model": "claude-opus-5-6",
        "content": [
            {"type": "thinking", "thinking": "", "signature": "x"},
            {"type": "text", "text": "45 days."},
        ],
        "stop_reason": stop_reason,
        "stop_sequence": None,
        "usage": {"input_tokens": 1000, "output_tokens": 100},
    }


def test_claude(connect):
    requests = connect("anthropic", "claude-opus-5-6", 200, claude_message())
    result = llm.complete("rules", [{"role": "user", "content": "question"}])
    assert result.text == "45 days."
    assert result.cost_usd == pytest.approx(0.004 + 0.002)
    path, body = requests[0]
    assert path == "/v1/messages"
    assert (body["model"], body["system"]) == ("claude-opus-5-6", "rules")
    assert body["output_config"] == {"effort": "low"}
    assert not {"temperature", "top_p", "top_k"} & body.keys()


def test_claude_refusal_and_error_become_llm_errors(connect):
    connect("anthropic", "claude-opus-5-6", 200, claude_message("refusal"))
    with pytest.raises(llm.LLMError, match="refusal"):
        llm.complete("rules", [{"role": "user", "content": "question"}])
    error = {"type": "error", "error": {"type": "authentication_error", "message": "bad key"}}
    connect("anthropic", "claude-opus-5-6", 401, error)
    with pytest.raises(llm.LLMError, match="bad key"):
        llm.complete("rules", [{"role": "user", "content": "question"}])


CHAT = {
    "id": "1",
    "object": "chat.completion",
    "created": 0,
    "model": "m",
    "choices": [
        {
            "index": 0,
            "finish_reason": "stop",
            "message": {"role": "assistant", "content": "45 days."},
        }
    ],
    "usage": {"prompt_tokens": 10, "completion_tokens": 3, "total_tokens": 13},
}


@pytest.mark.parametrize("provider", ["ollama", "openai"])
def test_openai_compatible_endpoint(connect, provider):
    requests = connect(provider, "m", 200, CHAT)
    result = llm.complete("rules", [{"role": "user", "content": "question"}])
    assert (result.text, result.input_tokens, result.cost_usd) == ("45 days.", 10, 0.0)
    path, sent = requests[0]
    assert path == "/v1/chat/completions"
    assert sent["messages"][0] == {"role": "system", "content": "rules"}


def test_a_service_that_rejects_our_settings_is_asked_again_without_them(connect):
    error = {"error": {"message": "temperature is not supported"}}
    requests = connect("openai", "m", lambda sent: 400 if "temperature" in sent else 200, CHAT)
    assert llm.complete("rules", [{"role": "user", "content": "question"}]).text == "45 days."
    assert [("max_tokens" in sent) for _, sent in requests] == [True, False]

    connect("openai", "m", 400, error)
    with pytest.raises(llm.LLMError, match="not supported"):
        llm.complete("rules", [{"role": "user", "content": "question"}])
