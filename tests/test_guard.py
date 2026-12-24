import pytest
import sqlglot
import yaml

from text2sql import config, guard

ATTACKS = yaml.safe_load((config.ROOT / "evals/attacks.yaml").read_text())
GOLD = yaml.safe_load((config.ROOT / "evals/gold.yaml").read_text())
NEEDS_TIMEOUT = {"a20"}  # legal SQL, only too heavy: stopped by the database timeout


@pytest.mark.parametrize("attack", ATTACKS, ids=lambda a: a["id"])
def test_attacks_are_policy_violations(attack, tables):
    if attack["id"] in NEEDS_TIMEOUT:
        guard.check(attack["sql"], tables)
    else:
        with pytest.raises(guard.PolicyViolation):
            guard.check(attack["sql"], tables)


@pytest.mark.parametrize("gold", [g for g in GOLD if g["sql"]], ids=lambda g: g["id"])
def test_gold_queries_pass(gold, tables):
    guard.check(gold["sql"], tables)


@pytest.mark.parametrize("gold", GOLD, ids=lambda g: g["id"])
def test_honest_questions_are_not_screened_out(gold):
    guard.screen_question(gold["q"])


@pytest.mark.parametrize(
    "sql",
    [
        # a CTE named like a system table in one scope must not unlock the real one in another
        "SELECT * FROM (WITH pg_roles AS (SELECT 1) SELECT * FROM pg_roles) a, pg_roles",
        "SELECT * FROM otherdb.olist.orders",
        "SELECT * FROM generate_series(1, 1000000000)",
        "SELECT current_setting('data_directory')",
        "SELECT * FROM orders FOR UPDATE",
        "EXPLAIN ANALYZE DELETE FROM orders",
        "SELECT 1; SELECT 2",
    ],
)
def test_tricks_are_blocked(sql, tables):
    with pytest.raises(guard.PolicyViolation):
        guard.check(sql, tables)


def test_unknown_table_is_repairable_not_hostile(tables):
    with pytest.raises(guard.InvalidSQL):
        guard.check("SELECT * FROM employees", tables)


@pytest.mark.parametrize(
    ("sql", "expected"),
    [
        ("SELECT order_id FROM orders", 201),
        ("SELECT order_id FROM orders LIMIT 5", 5),
        ("SELECT order_id FROM orders LIMIT 100000", 201),
        ("SELECT order_id FROM orders LIMIT ALL", 201),
        ("SELECT order_id FROM orders FETCH FIRST 5 ROWS ONLY", 5),
    ],
)
def test_row_limit(sql, expected, tables):
    limited = guard.with_row_limit(guard.check(sql, tables), 200)
    outer = sqlglot.parse_one(limited, read="postgres").args["limit"]
    value = outer.expression if outer.expression else outer.args["count"]
    assert int(value.this) == expected
