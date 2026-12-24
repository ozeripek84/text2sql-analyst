from streamlit.testing.v1 import AppTest

from text2sql import config, llm


def open_app(monkeypatch, reply: str, question: str) -> AppTest:
    monkeypatch.setattr(llm, "complete", lambda *_: llm.Reply(reply, 10, 5))
    app = AppTest.from_file(str(config.ROOT / "app.py"), default_timeout=60).run()
    return app.chat_input[0].set_value(question).run()


def test_shows_result_and_explanation(database, monkeypatch):
    app = open_app(
        monkeypatch,
        "```sql\nSELECT order_status, COUNT(*) FROM orders GROUP BY order_status\n```",
        "How many orders per status?",
    )
    assert not app.exception
    assert len(app.dataframe[0].value) > 1
    assert any("Tables used: orders" in m.value for m in app.markdown)


def test_shows_refusal(monkeypatch):
    app = open_app(monkeypatch, "", "Delete all canceled orders.")
    assert not app.exception
    assert "Refused" in app.error[0].value
