"""Does the measuring instrument measure? A perfect model must score 100 %, a mismatched one ~0."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1] / "evals"))
import run_eval  # noqa: E402

from text2sql import db, llm  # noqa: E402


def test_perfect_model_scores_full_marks_and_shuffled_predictions_do_not(database, monkeypatch):
    items = run_eval.load_olist()
    gold_rows = {i["id"]: db.run_readonly(i["sql"]).rows for i in items if i["sql"]}
    gold_rows = {k: rows for k, rows in gold_rows.items() if rows and rows[0][0] is not None}
    items = [i for i in items if i["id"] in gold_rows or not i["sql"]]
    answers = {i["q"]: i["sql"] or "CANNOT_ANSWER: not in the data" for i in items}

    def oracle(system, messages):
        question = messages[0]["content"].rsplit("Question: ", 1)[1]
        return llm.Reply(answers[question], 1, 1)

    monkeypatch.setattr(llm, "complete", oracle)
    summary, _ = run_eval.run_mode("retrieval_examples", items, gold_rows, budget=0)
    assert summary["accuracy"]["n"] >= 50
    assert summary["accuracy"]["hits"] == summary["accuracy"]["n"]
    assert summary["unanswerable_declined"]["hits"] == 10
    control = summary["control_shuffled_predictions"]
    assert control["hits"] <= 0.1 * control["n"]
