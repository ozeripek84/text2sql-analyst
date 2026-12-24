import yaml
from sqlglot import parse_one

from text2sql import config
from text2sql.knowledge import olist, tokens

GOLD = yaml.safe_load((config.ROOT / "evals/gold.yaml").read_text())


def normal(sql: str) -> str:
    return parse_one(sql, read="postgres").sql("postgres", normalize=True)


def test_example_memory_does_not_leak_the_gold_set():
    examples = olist().examples
    gold_questions = {" ".join(tokens(g["q"])) for g in GOLD}
    gold_sql = {normal(g["sql"]) for g in GOLD if g["sql"]}
    assert not gold_questions & {" ".join(tokens(e["q"])) for e in examples}
    assert not gold_sql & {normal(e["sql"]) for e in examples}


def test_retrieval_picks_the_obvious_table():
    context = olist().retrieve("What is the average review score?")
    assert "order_reviews" in context.tables
    assert len(context.tables) < len(olist().tables)


def test_bridge_tables_are_added():
    tables = olist()._connect(["customers", "sellers"])
    assert {"customers", "orders", "order_items", "sellers"} == set(tables)


def test_unknown_words_fall_back_to_the_full_schema():
    assert olist().retrieve("xyzzy").tables == list(olist().tables)


def test_knowledge_describes_the_real_columns(database):
    from text2sql import db

    with db.connect_admin() as conn:
        rows = conn.execute(
            "SELECT table_name, column_name FROM information_schema.columns "
            "WHERE table_schema = %s",
            [config.SCHEMA],
        ).fetchall()
    described = {(t, c) for t, d in olist().tables.items() for c in d["columns"]}
    assert described == set(rows)


def test_database_without_glossary_or_examples():
    from text2sql.knowledge import Knowledge

    schema = {"tables": {"hero": {"description": "heroes", "columns": {"name": "hero name"}}}}
    context = Knowledge(schema, []).retrieve("Which hero?", examples=3)
    assert (context.tables, context.notes, context.examples) == (["hero"], [], [])


def test_zip_code_table_is_not_used_as_a_shortcut():
    tables = olist()._connect(["sellers", "geolocation", "customers"])
    assert {"orders", "order_items"} <= set(tables)
