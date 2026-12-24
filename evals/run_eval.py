"""Execution accuracy of three prompt strategies, plus two negative controls.

    uv run python evals/run_eval.py                  # Olist gold set, every strategy
    uv run python evals/run_eval.py --dataset bird   # external check (run evals/bird.py first)
    uv run python evals/run_eval.py --oracle         # self-test: a perfect model must score 100 %

Writes evals/results/<dataset>__<model>.json. README tables are generated from these files.
"""

import argparse
import json
import math
import random
import re
import sys
import time
from datetime import date
from pathlib import Path

import sqlglot
import yaml
from scoring import same_result
from sqlglot import exp

from text2sql import config, db, llm, pipeline
from text2sql.knowledge import Context, Knowledge, olist

RESULTS = Path(__file__).parent / "results"
LEVELS = ("easy", "medium", "hard")


def tables_in(sql: str) -> set[str]:
    tree = sqlglot.parse_one(sql, read="postgres")
    ctes = {c.alias_or_name.lower() for c in tree.find_all(exp.CTE)}
    return {t.name.lower() for t in tree.find_all(exp.Table)} - ctes


def contexts(mode: str, items: list[dict]) -> list[Context]:
    if mode == "full_schema":
        return [i["knowledge"].full() for i in items]
    if mode == "retrieval":
        return [i["knowledge"].retrieve(i["q"]) for i in items]
    found = [i["knowledge"].retrieve(i["q"], examples=3) for i in items]
    if mode == "retrieval_examples":
        return found
    # Control: same amount of context, but retrieved for somebody else's question.
    order = list(range(len(items)))
    random.Random(0).shuffle(order)
    shuffled = [None] * len(items)
    for db_name in {i["knowledge"].schema_name for i in items}:
        members = [n for n in order if items[n]["knowledge"].schema_name == db_name]
        for a, b in zip(members, members[1:] + members[:1], strict=True):
            shuffled[a] = found[b]
    return shuffled


def summarise(records: list[dict]) -> dict:
    answerable = [r for r in records if r["level"] != "unanswerable"]
    off_topic = [r for r in records if r["level"] == "unanswerable"]

    def rate(rows, key):
        return {"hits": sum(bool(r[key]) for r in rows), "n": len(rows)}

    return {
        "accuracy": rate(answerable, "correct"),
        "accuracy_extra_columns_ok": rate(answerable, "correct_lenient"),
        "by_level": {
            level: rate([r for r in answerable if r["level"] == level], "correct")
            for level in dict.fromkeys(r["level"] for r in answerable)
        },
        "answered_but_wrong": sum(
            r["status"] == "answered" and not r["correct"] for r in answerable
        ),
        "declined": sum(r["status"] != "answered" for r in answerable),
        "unanswerable_declined": rate(off_topic, "correct"),
        "needed_tables_in_prompt": rate(answerable, "tables_ok"),
        "repair_used": sum(r["attempts"] > 1 for r in records),
        "repair_helped": sum(r["attempts"] > 1 and r["correct"] for r in answerable),
        "input_tokens_per_question": round(sum(r["input_tokens"] for r in records) / len(records)),
        "output_tokens_per_question": round(
            sum(r["output_tokens"] for r in records) / len(records)
        ),
        "cost_usd_total": round(sum(r["cost_usd"] for r in records), 4),
        "median_seconds": sorted(r["seconds"] for r in records)[len(records) // 2],
    }


def versus(baseline: list[dict], records: list[dict]) -> dict:
    """Paired comparison on the same questions: gained, lost and the exact McNemar p-value."""
    pairs = [
        (a["correct"], b["correct"])
        for a, b in zip(baseline, records, strict=True)
        if a["level"] != "unanswerable"
    ]
    gained = sum(b and not a for a, b in pairs)
    lost = sum(a and not b for a, b in pairs)
    n = gained + lost
    tail = sum(math.comb(n, k) for k in range(min(gained, lost) + 1)) / 2**n
    return {"gained": gained, "lost": lost, "p_value": round(min(1.0, 2 * tail), 3)}


def shuffled_prediction_score(records: list[dict], gold_rows: dict[str, list]) -> dict:
    """Control: score every prediction against the *next* question's gold. Must be close to zero."""
    answerable = [r for r in records if r["id"] in gold_rows]
    ids = [r["id"] for r in answerable]
    hits = sum(
        same_result(gold_rows[other], r["_rows"])
        for r, other in zip(answerable, ids[1:] + ids[:1], strict=True)
    )
    return {"hits": hits, "n": len(ids)}


def run_mode(mode: str, items: list[dict], gold_rows: dict, budget: float) -> tuple[dict, list]:
    records, spent = [], 0.0
    for item, context in zip(items, contexts(mode, items), strict=True):
        start = time.perf_counter()
        answer = pipeline.ask(item["q"], context, item["knowledge"])
        spent += answer.cost_usd
        gold = gold_rows.get(item["id"])
        answered = answer.status == "answered"
        records.append(
            {
                "id": item["id"],
                "level": item["level"],
                "status": answer.status,
                "correct": answered and same_result(gold, answer.rows) if gold else not answered,
                "correct_lenient": bool(gold)
                and answered
                and same_result(gold, answer.rows, extra_columns=True),
                "tables_ok": not gold or tables_in(item["sql"]) <= set(context.tables),
                "sql": " ".join(answer.sql.split()),
                "message": answer.message[:200],
                "attempts": len(answer.attempts),
                "input_tokens": answer.input_tokens,
                "output_tokens": answer.output_tokens,
                "cost_usd": answer.cost_usd,
                "seconds": round(time.perf_counter() - start, 2),
                "_rows": answer.rows,
            }
        )
        if spent > budget:
            sys.exit(f"Stopped: ${spent:.2f} spent, budget is ${budget:.2f}")
    summary = summarise(records)
    summary["control_shuffled_predictions"] = shuffled_prediction_score(records, gold_rows)
    for r in records:
        del r["_rows"]
    return summary, records


def oracle(items: list[dict]):
    """A model that always knows the gold SQL. Anything below 100 % is a bug in our own code."""
    answers = {i["q"]: i["sql"] or "CANNOT_ANSWER: not in the data" for i in items}

    def complete(system: str, messages: list[dict]) -> llm.Reply:
        question = messages[0]["content"].rsplit("Question: ", 1)[1]
        return llm.Reply(f"```sql\n{answers[question]}\n```", 1, 1)

    return complete


def load_olist() -> list[dict]:
    gold = yaml.safe_load((config.ROOT / "evals/gold.yaml").read_text())
    knowledge: Knowledge = olist()
    return [{**g, "knowledge": knowledge} for g in gold]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dataset", choices=["olist", "bird"], default="olist")
    parser.add_argument("--oracle", action="store_true", help="self-test without a model")
    parser.add_argument("--budget", type=float, default=1.0, help="stop above this many USD")
    parser.add_argument(
        "--modes",
        nargs="+",
        default=["full_schema", "retrieval", "retrieval_examples", "control_shuffled_retrieval"],
    )
    args = parser.parse_args()
    # A busy laptop must not turn a right answer into a wrong one.
    config.STATEMENT_TIMEOUT_MS = 30_000

    if args.dataset == "bird":
        from bird import load_bird

        items = load_bird()
    else:
        items = load_olist()
    gold_rows = {
        i["id"]: db.run_readonly(i["sql"], i["knowledge"].schema_name).rows
        for i in items
        if i["sql"]
    }

    output = {
        "dataset": args.dataset,
        "model": config.LLM_MODEL,
        "provider": config.LLM_PROVIDER,
        "date": date.today().isoformat(),
        "questions": len(items),
        "modes": {},
    }
    if args.oracle:
        llm.complete = oracle(items)
        summary, _ = run_mode("retrieval", items, gold_rows, budget=0)
        path = RESULTS / f"oracle__{args.dataset}.json"
        path.write_text(json.dumps(summary, indent=1) + "\n")
        print(f"perfect model: {summary['accuracy']}, wrote {path}")
        return
    llm.complete("Reply with OK.", [{"role": "user", "content": "OK?"}])  # warm up
    left = args.budget
    for mode in args.modes:
        summary, records = run_mode(mode, items, gold_rows, left)
        left -= summary["cost_usd_total"]
        if baseline := output["modes"].get("full_schema"):
            summary["vs_full_schema"] = versus(baseline["records"], records)
        output["modes"][mode] = {"summary": summary, "records": records}
        a = summary["accuracy"]
        print(f"{mode:28} {a['hits']}/{a['n']}  {json.dumps(summary)}", flush=True)
    model = re.sub(r"[^\w.-]+", "-", config.LLM_MODEL)
    path = RESULTS / f"{args.dataset}__{model}.json"
    path.write_text(json.dumps(output, indent=1, ensure_ascii=False) + "\n")
    print("wrote", path)


if __name__ == "__main__":
    main()
