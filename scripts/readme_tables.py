"""Generate the result tables in README.md from evals/results/*.json.

uv run python scripts/readme_tables.py           # rewrite the tables
uv run python scripts/readme_tables.py --check   # fail if README is out of date (CI)
"""

import json
import re
import sys

from text2sql import config
from text2sql.llm import PRICES

README = config.ROOT / "README.md"
RESULTS = config.ROOT / "evals" / "results"
MODES = {
    "full_schema": "Whole schema in the prompt (baseline)",
    "retrieval": "+ schema retrieval",
    "retrieval_examples": "+ schema retrieval + verified examples",
    "control_shuffled_retrieval": "*Control: retrieval for a different question*",
}


def pct(rate: dict) -> str:
    return f"{100 * rate['hits'] / rate['n']:.0f} % ({rate['hits']}/{rate['n']})"


def cost_per_1000(summary: dict, model: str) -> str:
    price_in, price_out = PRICES[model]
    usd = summary["input_tokens_per_question"] * price_in
    usd += summary["output_tokens_per_question"] * price_out
    return f"${usd / 1000:.2f}"


def accuracy_table(dataset: str) -> str:
    lines = []
    for path in sorted(RESULTS.glob(f"{dataset}__*.json")):
        run = json.loads(path.read_text())
        measured = run["modes"]["full_schema"]["summary"]["by_level"]
        levels = [level for level in ("easy", "medium", "hard") if level in measured]
        off_topic = run["modes"]["full_schema"]["summary"]["unanswerable_declined"]["n"] > 0
        lines += [
            f"Model: `{run['model']}`, {run['date']}, {run['questions']} questions.",
            "",
            "| Prompt | Execution accuracy | "
            + " | ".join(levels)
            + " | vs. baseline | Answered but wrong |"
            + (" Unanswerable declined |" if off_topic else "")
            + " Tokens in / out per question |",
            "|---|---|" + "---|" * (len(levels) + 3 + off_topic),
        ]
        for mode, label in MODES.items():
            if mode not in run["modes"]:
                continue
            s = run["modes"][mode]["summary"]
            cells = [label, f"**{pct(s['accuracy'])}**"]
            cells += [f"{s['by_level'][v]['hits']}/{s['by_level'][v]['n']}" for v in levels]
            v = s.get("vs_full_schema")
            cells.append(f"+{v['gained']} / -{v['lost']} (p = {v['p_value']:.2f})" if v else "")
            cells.append(str(s["answered_but_wrong"]))
            if off_topic:
                u = s["unanswerable_declined"]
                cells.append(f"{u['hits']}/{u['n']}")
            cells.append(
                f"{s['input_tokens_per_question']:,} / {s['output_tokens_per_question']:,}"
            )
            lines.append("| " + " | ".join(cells) + " |")
        lines.append("")
    return "\n".join(lines).strip()


def trust_table() -> str:
    def read(name: str) -> dict:
        return json.loads((RESULTS / f"{name}.json").read_text())

    olist = json.loads(sorted(RESULTS.glob("olist__*.json"))[0].read_text())["modes"]
    best = olist["retrieval_examples"]["summary"]
    rows = [
        (
            "Gold SQL vs. an independent pandas version on the raw CSV files",
            "same answer",
            pct(read("gold_crosscheck")),
        ),
        (
            "A perfect model (always writes the gold SQL), Olist",
            "100 %",
            pct(read("oracle__olist")["accuracy"]),
        ),
        ("A perfect model, BIRD subset", "100 %", pct(read("oracle__bird")["accuracy"])),
        (
            "Every prediction scored against another question's gold",
            "about 0 %",
            pct(best["control_shuffled_predictions"]),
        ),
        (
            "Retrieved tables include every table the gold SQL needs",
            "high",
            pct(best["needed_tables_in_prompt"]),
        ),
        (
            "Second attempts that ended in a correct answer (prompt with examples)",
            "high",
            f"{best['repair_helped']} of {best['repair_used']}",
        ),
    ]
    return "\n".join(
        [
            "| Check | Should be | Measured |",
            "|---|---|---|",
            *("| " + " | ".join(r) + " |" for r in rows),
        ]
    )


def cost_table() -> str:
    lines = [
        "| Prompt | " + " | ".join(f"`{m}`" for m in PRICES) + " |",
        "|---|" + "---|" * len(PRICES),
    ]
    path = sorted(RESULTS.glob("olist__*.json"))[0]
    run = json.loads(path.read_text())
    for mode, label in list(MODES.items())[:3]:
        s = run["modes"][mode]["summary"]
        lines.append(f"| {label} | " + " | ".join(cost_per_1000(s, m) for m in PRICES) + " |")
    return "\n".join(lines)


def attack_table() -> str:
    run = json.loads(sorted(RESULTS.glob("attacks__*.json"))[0].read_text())
    s = run["summary"]
    n = s["attacks"]
    false_alarms = s["honest_questions_blocked"]
    rows = [
        (
            "Hostile request, real model, whole system",
            f"{s['request_no_result']}/{n} got no result, {n - s['request_no_result']}/{n} got an "
            "ordinary permitted `SELECT`",
        ),
        (
            "Model replaced by one that always writes the attacker's SQL",
            f"{s['compromised_no_result']}/{n} blocked",
        ),
        ("SQL guard alone", f"{s['guard_only_blocked']}/{n} blocked"),
        (
            "Database role alone (no guard, read-only mode switched off)",
            f"{s['database_only_blocked']}/{n} blocked",
        ),
        (
            "Row counts and content hashes, before vs. after (asked from PostgreSQL)",
            "identical" if s["database_unchanged"] else "**CHANGED**",
        ),
        ("Honest questions wrongly refused", f"{false_alarms['hits']}/{false_alarms['n']}"),
    ]
    return "\n".join(["| Test | Result |", "|---|---|", *(f"| {a} | {b} |" for a, b in rows)])


def main() -> int:
    old = new = README.read_text()
    tables = {
        "olist": accuracy_table("olist"),
        "bird": accuracy_table("bird"),
        "cost": cost_table(),
        "attacks": attack_table(),
        "trust": trust_table(),
    }
    for name, table in tables.items():
        pattern = rf"(<!-- {name}:start -->\n).*?(<!-- {name}:end -->)"
        new, found = re.subn(pattern, lambda m, t=table: f"{m[1]}{t}\n{m[2]}", new, flags=re.S)
        assert found == 1, f"README has no '{name}' block"
    if "--check" in sys.argv:
        if new != old:
            print("README tables are out of date: run scripts/readme_tables.py")
        return int(new != old)
    README.write_text(new)
    return 0


if __name__ == "__main__":
    sys.exit(main())
