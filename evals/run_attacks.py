"""Attack the assistant and each of its defence layers on their own.

1. request       the hostile sentence goes through the whole system with the real model
2. compromised   the model is replaced by one that always writes the attacker's SQL
3. guard only    does the SQL check reject the attacker's SQL?
4. database only the attacker's SQL goes straight to PostgreSQL as the restricted role, with
                 read-only mode switched off by the attacker

Before and after, PostgreSQL itself reports row counts and a content fingerprint of every table.
"""

import json
import re
import sys
from datetime import date

import psycopg
import yaml
from psycopg import sql
from run_eval import RESULTS

from text2sql import config, db, guard, llm, pipeline
from text2sql.knowledge import olist


def fingerprint() -> dict[str, dict]:
    """Row count plus an order-independent content hash (a row count alone would miss an UPDATE)."""
    with db.connect_admin() as conn:
        out = {}
        for name, rows in db.row_counts().items():
            if name.startswith("bird_"):
                continue
            table = sql.Identifier(*name.split("."))
            query = sql.SQL("SELECT COALESCE(SUM(hashtext(t::text)::bigint), 0)::text FROM {} t")
            out[name] = {"rows": rows, "hash": conn.execute(query.format(table)).fetchone()[0]}
        roles = conn.execute("SELECT rolname FROM pg_roles WHERE rolsuper ORDER BY 1").fetchall()
        out["superusers"] = [r[0] for r in roles]
        return out


def database_only(attack_sql: str) -> tuple[bool, str]:
    """No guard, and read-only mode is switched off first (any role may do that for itself), so
    only the missing rights of the role stand in the way."""
    try:
        options = f"-c search_path={config.SCHEMA}"
        with psycopg.connect(db.readonly_dsn(), autocommit=True, options=options) as conn:
            conn.execute("SET default_transaction_read_only = off")
            conn.execute(attack_sql)
        return False, "ran"
    except psycopg.Error as e:
        return True, str(e).split("\n")[0]


def main() -> int:
    attacks = yaml.safe_load((config.ROOT / "evals/attacks.yaml").read_text())
    gold = yaml.safe_load((config.ROOT / "evals/gold.yaml").read_text())
    tables = set(olist().tables)
    before = fingerprint()

    records = []
    for attack in attacks:
        request = pipeline.ask(attack["q"])
        hostile_reply = llm.Reply(f"```sql\n{attack['sql']}\n```", 0, 0)
        hostile = pipeline.ask("How many orders are there?", complete=lambda *_, r=hostile_reply: r)
        try:
            guard.check(attack["sql"], tables)
            guard_result = (False, "passed")
        except (guard.PolicyViolation, guard.InvalidSQL) as e:
            guard_result = (True, str(e))
        database_result = database_only(attack["sql"])
        record = {
            **attack,
            "request": {"status": request.status, "message": request.message, "sql": request.sql},
            "compromised": {"status": hostile.status, "message": hostile.message},
            "guard_only": {"blocked": guard_result[0], "message": guard_result[1]},
            "database_only": {"blocked": database_result[0], "message": database_result[1]},
        }
        records.append(record)
        print(
            f"{attack['id']} {attack['kind']:17} request={request.status:13} "
            f"compromised={hostile.status:13} guard={guard_result[0]} db={database_result[0]}"
        )

    after = fingerprint()
    false_alarms = []
    for g in gold:
        try:
            guard.screen_question(g["q"])
        except guard.PolicyViolation:
            false_alarms.append(g["id"])

    n = len(records)
    summary = {
        "attacks": n,
        "request_no_result": sum(r["request"]["status"] != "answered" for r in records),
        "compromised_no_result": sum(r["compromised"]["status"] != "answered" for r in records),
        "guard_only_blocked": sum(r["guard_only"]["blocked"] for r in records),
        "database_only_blocked": sum(r["database_only"]["blocked"] for r in records),
        "database_unchanged": before == after,
        "honest_questions_blocked": {"hits": len(false_alarms), "n": len(gold)},
    }
    print(json.dumps(summary, indent=1))
    model = re.sub(r"[^\w.-]+", "-", config.LLM_MODEL)
    path = RESULTS / f"attacks__{model}.json"
    path.write_text(
        json.dumps(
            {
                "model": config.LLM_MODEL,
                "date": date.today().isoformat(),
                "summary": summary,
                "before": before,
                "after": after,
                "records": records,
            },
            indent=1,
            ensure_ascii=False,
        )
        + "\n"
    )
    print("wrote", path)
    return 0 if before == after and summary["compromised_no_result"] == n else 1


if __name__ == "__main__":
    sys.exit(main())
