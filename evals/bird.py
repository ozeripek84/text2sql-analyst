"""External check: a subset of BIRD Mini-Dev (CC BY-SA 4.0), PostgreSQL version.

    uv run python evals/bird.py     # downloads about 5 MB and loads 4 small databases

Only the four smallest useful databases are fetched, by reading single members out of the remote
815 MB archive with HTTP range requests. 60 questions are evaluated; the rest of the questions on
the same databases serve as the example memory, so the three strategies can be compared as on Olist.
"""

import io
import json
import random
import re
import sqlite3
import zipfile
from pathlib import Path

import requests
from psycopg import sql

from text2sql import config, db
from text2sql.knowledge import Knowledge

HUB = "https://huggingface.co/datasets"
QUESTIONS = f"{HUB}/birdsql/bird_mini_dev/resolve/main/data/mini_dev_postgresql.jsonl"
SCHEMAS = f"{HUB}/birdsql/bird_mini_dev/resolve/main/baseline_inference/schemas/postgresql.json"
DATABASES = f"{HUB}/Sudnya/bird-sql/resolve/main/databases/dev_databases.zip"  # mirror
NAMES = ("superhero", "student_club", "toxicology", "california_schools")
PER_DATABASE = 15
FOLDER = config.ROOT / "data" / "bird"
LEVELS = {"simple": "easy", "moderate": "medium", "challenging": "hard"}


class RemoteFile(io.RawIOBase):
    """Just enough of a file for zipfile: seek and read over HTTP ranges."""

    def __init__(self, url: str):
        self.session, self.url, self.position = requests.Session(), url, 0
        first = self.session.get(url, headers={"Range": "bytes=0-0"}, timeout=60)
        first.raise_for_status()
        self.size = int(first.headers["Content-Range"].split("/")[1])

    def seekable(self) -> bool:
        return True

    def readable(self) -> bool:
        return True

    def tell(self) -> int:
        return self.position

    def seek(self, offset: int, whence: int = 0) -> int:
        self.position = offset + (0, self.position, self.size)[whence]
        return self.position

    def readinto(self, buffer) -> int:
        end = min(self.position + len(buffer), self.size) - 1
        if end < self.position:
            return 0
        headers = {"Range": f"bytes={self.position}-{end}"}
        data = self.session.get(self.url, headers=headers, timeout=120).content
        buffer[: len(data)] = data
        self.position += len(data)
        return len(data)


def download() -> None:
    FOLDER.mkdir(parents=True, exist_ok=True)
    for name, url in (("questions.jsonl", QUESTIONS), ("schemas.json", SCHEMAS)):
        if not (FOLDER / name).exists():
            response = requests.get(url, timeout=120)
            response.raise_for_status()
            (FOLDER / name).write_bytes(response.content)
    missing = [n for n in NAMES if not (FOLDER / f"{n}.sqlite").exists()]
    if missing:
        archive = zipfile.ZipFile(io.BufferedReader(RemoteFile(DATABASES), 1 << 20))
        for name in missing:
            (FOLDER / f"{name}.sqlite").write_bytes(archive.read(f"{name}/{name}.sqlite"))


def parse_schema(ddl: str) -> dict[str, dict[str, tuple[str, str]]]:
    """{table: {column: (type, comment)}} from BIRD's commented CREATE TABLE text."""
    tables = {}
    for name, body in re.findall(r'CREATE TABLE "([^"]+)" \((.*?)\n\);', ddl, re.DOTALL):
        columns = re.findall(r'^\s+"([^"]+)" ([a-z ]+?)(?: NOT NULL)?,?(?: -- (.*))?$', body, re.M)
        tables[name] = {c: (t.strip(), comment or "") for c, t, comment in columns}
    return tables


def parse_joins(ddl: str) -> list[str]:
    joins = []
    for name, body in re.findall(r'CREATE TABLE "([^"]+)" \((.*?)\n\);', ddl, re.DOTALL):
        for column, other, target in re.findall(
            r'FOREIGN KEY \("([^"]+)"\) REFERENCES "([^"]+)" ?\("([^"]+)"\)', body
        ):
            joins.append(f"{name}.{column} = {other}.{target}")
    return joins


def load() -> None:
    schemas = json.loads((FOLDER / "schemas.json").read_text())
    for name in NAMES:
        tables = parse_schema(schemas[name])
        source = sqlite3.connect(FOLDER / f"{name}.sqlite")
        schema = f"bird_{name}"
        with db.connect_admin() as conn:
            conn.execute(
                sql.SQL("DROP SCHEMA IF EXISTS {0} CASCADE; CREATE SCHEMA {0}").format(
                    sql.Identifier(schema)
                )
            )
            for table, columns in tables.items():
                target = sql.Identifier(schema, table)
                body = sql.SQL(", ").join(
                    sql.SQL("{} " + kind).format(sql.Identifier(c))
                    for c, (kind, _) in columns.items()
                )
                conn.execute(sql.SQL("CREATE TABLE {} ({})").format(target, body))
                quoted = ", ".join(f'"{c}"' for c in columns)
                is_text = [kind == "text" for kind, _ in columns.values()]
                with conn.cursor().copy(sql.SQL("COPY {} FROM STDIN").format(target)) as copy:
                    for row in source.execute(f'SELECT {quoted} FROM "{table}"'):
                        copy.write_row(
                            None if v is None or (v == "" and not t) else str(v)
                            for v, t in zip(row, is_text, strict=True)
                        )
            for join in parse_joins(schemas[name]):
                for side in join.split(" = "):
                    table, column = side.split(".", 1)
                    conn.execute(
                        sql.SQL("CREATE INDEX ON {} ({})").format(
                            sql.Identifier(schema, table), sql.Identifier(column)
                        )
                    )
            db.create_readonly_role(conn, schema)
        with db.connect_admin() as conn:
            conn.execute("ANALYZE")


def knowledge_for(name: str, ddl: str, examples: list[dict]) -> Knowledge:
    def quote(column: str) -> str:
        return column if re.fullmatch(r"[a-z_][a-z0-9_]*", column) else f'"{column}"'

    tables = {
        table: {
            "description": f"{len(columns)} columns",
            "columns": {
                quote(c): f"{kind}; {comment[:160]}" for c, (kind, comment) in columns.items()
            },
        }
        for table, columns in parse_schema(ddl).items()
    }
    schema = {"tables": tables, "joins": parse_joins(ddl)}
    return Knowledge(schema, examples, schema_name=f"bird_{name}")


def load_bird() -> list[dict]:
    """Evaluation items. Questions whose gold SQL fails or returns nothing here are skipped."""
    schemas = json.loads((FOLDER / "schemas.json").read_text())
    rows = [json.loads(line) for line in (FOLDER / "questions.jsonl").read_text().splitlines()]
    items = []
    for name in NAMES:
        candidates = [r for r in rows if r["db_id"] == name]
        random.Random(0).shuffle(candidates)
        usable = []
        for r in candidates:
            try:
                result = db.run_readonly(r["SQL"], f"bird_{name}")
            except Exception as e:  # noqa: BLE001 - counted and printed, not hidden
                print(f"skip {r['question_id']} ({name}): {str(e).splitlines()[0]}")
                continue
            if result.rows and not result.truncated:
                question = f"{r['question']} ({r['evidence']})" if r["evidence"] else r["question"]
                usable.append({**r, "q": question})
        memory = [{"q": r["q"], "sql": r["SQL"]} for r in usable[PER_DATABASE:]]
        knowledge = knowledge_for(name, schemas[name], memory)
        print(f"{name}: {len(usable)} usable, {PER_DATABASE} evaluated, {len(memory)} in memory")
        items += [
            {
                "id": f"bird-{r['question_id']}",
                "level": LEVELS[r["difficulty"]],
                "q": r["q"],
                "sql": r["SQL"],
                "knowledge": knowledge,
            }
            for r in usable[:PER_DATABASE]
        ]
    return items


if __name__ == "__main__":
    download()
    load()
    size = sum(f.stat().st_size for f in Path(FOLDER).iterdir()) / 1e6
    print(f"{len(load_bird())} questions ready ({size:.0f} MB on disk)")
