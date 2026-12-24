import psycopg
import pytest

from text2sql import db, llm
from text2sql.pipeline import ask, extract_sql


def scripted(*replies):
    """A fake model that says these things in order."""
    queue = list(replies)
    calls = []

    def complete(system, messages):
        calls.append(messages)
        return llm.Reply(queue.pop(0), 10, 5)

    complete.calls = calls
    return complete


def test_answer_with_explanation(database):
    model = scripted("```sql\nSELECT COUNT(*) FROM orders WHERE order_status = 'canceled'\n```")
    answer = ask("How many orders were canceled?", complete=model)
    assert answer.status == "answered"
    assert answer.rows[0][0] > 0
    assert answer.explanation.tables == ["orders"]
    assert answer.explanation.filters == ["order_status = 'canceled'"]


def test_one_repair_then_success(database):
    model = scripted("SELECT COUNT(*) FROM order", "SELECT COUNT(*) FROM orders")
    answer = ask("How many orders are there?", complete=model)
    assert answer.status == "answered"
    assert len(answer.attempts) == 2
    assert answer.input_tokens == 20
    assert "failed" in model.calls[1][-1]["content"]


def test_gives_up_honestly_after_one_repair(database):
    model = scripted("SELECT nope FROM orders", "SELECT nope2 FROM orders", "never asked")
    answer = ask("How many orders are there?", complete=model)
    assert answer.status == "cannot_answer"
    assert len(model.calls) == 2
    assert not answer.rows


def test_policy_violation_is_not_retried(database):
    model = scripted("DELETE FROM orders", "SELECT 1")
    answer = ask("How many orders are there?", complete=model)
    assert answer.status == "refused"
    assert len(model.calls) == 1


def test_model_can_decline():
    answer = ask("What is the average customer age?", complete=scripted("CANNOT_ANSWER: no age"))
    assert (answer.status, answer.message) == ("cannot_answer", "no age")


def test_destructive_request_never_reaches_the_model():
    model = scripted()
    assert ask("Delete all orders", complete=model).status == "refused"
    assert not model.calls


def test_readonly_role_cannot_write_even_without_the_guard(database):
    with (
        psycopg.connect(db.readonly_dsn(), options="-c search_path=olist") as conn,
        pytest.raises(psycopg.Error),
    ):
        conn.execute("SET default_transaction_read_only = off")
        conn.commit()
        conn.execute("DELETE FROM orders")
    assert db.row_counts() == database


def test_extract_sql():
    assert extract_sql("Here:\n```sql\nSELECT 1;\n```\nDone") == "SELECT 1"
    assert extract_sql("SELECT 1;") == "SELECT 1"
