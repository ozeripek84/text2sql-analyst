"""PostgreSQL access. Everything a model writes runs through `run_readonly`."""

from dataclasses import dataclass
from functools import lru_cache

import psycopg
from psycopg import conninfo, sql

from text2sql import config

READONLY_ROLE = "analyst_ro"
READONLY_PASSWORD = "analyst_ro"  # local demo role: SELECT on one schema, nothing else


@dataclass
class Result:
    columns: list[str]
    rows: list[tuple]
    truncated: bool = False


@lru_cache(maxsize=1)
def admin_dsn() -> str:
    if config.DATABASE_URL:
        return config.DATABASE_URL
    from pixeltable_pgserver import get_server

    global _server  # keep the handle alive: the server stops when it is garbage collected
    _server = get_server(config.PGDATA)
    return _server.get_uri()


def readonly_dsn() -> str:
    return conninfo.make_conninfo(admin_dsn(), user=READONLY_ROLE, password=READONLY_PASSWORD)


def connect_admin() -> psycopg.Connection:
    return psycopg.connect(admin_dsn())


def create_readonly_role(conn: psycopg.Connection, schema: str) -> None:
    """Second line of defence: even SQL that slips past the guard cannot write or look around."""
    role = sql.Identifier(READONLY_ROLE)
    exists = conn.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", [READONLY_ROLE]).fetchone()
    if not exists:
        conn.execute(
            sql.SQL(
                "CREATE ROLE {} LOGIN PASSWORD {} NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT"
            ).format(role, sql.Literal(READONLY_PASSWORD))
        )
    for statement in (
        "ALTER ROLE {role} SET default_transaction_read_only = on",
        "ALTER ROLE {role} SET statement_timeout = {timeout}",
        "REVOKE ALL ON SCHEMA public FROM PUBLIC",
        "GRANT USAGE ON SCHEMA {schema} TO {role}",
        "GRANT SELECT ON ALL TABLES IN SCHEMA {schema} TO {role}",
    ):
        conn.execute(
            sql.SQL(statement).format(
                role=role,
                schema=sql.Identifier(schema),
                timeout=sql.Literal(config.STATEMENT_TIMEOUT_MS),
            )
        )


def run_readonly(
    query: str, schema: str = config.SCHEMA, max_rows: int = config.MAX_ROWS
) -> Result:
    options = f"-c search_path={schema} -c statement_timeout={config.STATEMENT_TIMEOUT_MS}"
    with psycopg.connect(readonly_dsn(), options=options) as conn:
        conn.read_only = True
        cur = conn.execute(query)
        rows = cur.fetchmany(max_rows + 1)
        columns = [d.name for d in cur.description or []]
    return Result(columns, rows[:max_rows], truncated=len(rows) > max_rows)


def row_counts() -> dict[str, int]:
    """Row count of every user table, asked from the database itself."""
    with connect_admin() as conn:
        tables = conn.execute(
            "SELECT schemaname, tablename FROM pg_tables "
            "WHERE schemaname NOT IN ('pg_catalog', 'information_schema') ORDER BY 1, 2"
        ).fetchall()
        return {
            f"{s}.{t}": conn.execute(
                sql.SQL("SELECT count(*) FROM {}").format(sql.Identifier(s, t))
            ).fetchone()[0]
            for s, t in tables
        }
