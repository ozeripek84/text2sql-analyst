"""The safety gate: decide from the parsed SQL, never from the model's good intentions.

Everything is an allowlist. A statement passes only if it is one SELECT, touches only known tables
of the allowed schema, and calls only known-harmless functions.
"""

import logging
import re

import sqlglot
from sqlglot import exp

from text2sql import config

logging.getLogger("sqlglot").setLevel(logging.ERROR)


class PolicyViolation(Exception):
    """The query tries something that is not allowed. Never retried."""


class InvalidSQL(Exception):
    """The query is broken. The model gets one chance to repair it."""


FORBIDDEN_NODES = (
    exp.DML,
    exp.DDL,
    exp.Command,
    exp.Copy,
    exp.Drop,
    exp.Alter,
    exp.Grant,
    exp.Revoke,
    exp.Set,
    exp.TruncateTable,
    exp.Transaction,
    exp.Commit,
    exp.Rollback,
    exp.Into,
    exp.Lock,
    exp.Merge,
)

# Functions sqlglot knows, by class name.
ALLOWED_FUNCTIONS = set(
    """
    Abs And ArrayAgg Avg Case Cast Ceil Coalesce Collate Concat ConcatWs Corr Count CountIf
    CumeDist CurrentDate CurrentTimestamp Date DateAdd DateDiff DateFromParts DateSub
    DateTrunc Day DayOfMonth DayOfWeek DayOfYear DenseRank Exists Exp Extract FirstValue Floor
    Greatest GroupConcat Hour If Initcap JustifyInterval Lag LastValue Lead Least Left Length
    Ln Log LogicalAnd LogicalOr Lower MakeInterval Max Median Min Minute Mode Month NthValue
    Ntile Nullif Or PercentRank PercentileCont PercentileDisc Pow Quantile Quarter Rank
    RegexpLike RegexpReplace Replace Right Round RowNumber Second Sign Split SplitPart Sqrt
    Stddev StddevPop StddevSamp StrPosition StrToDate StrToTime Substring Sum TimeToStr
    TimestampTrunc ToChar ToNumber Trim Trunc TryCast Upper Variance VariancePop Week Xor Year
    """.split()
)
# Functions sqlglot does not model (they arrive as Anonymous), by SQL name.
ALLOWED_ANONYMOUS = {"age", "date_part", "to_char", "to_date", "to_number", "justify_days", "btrim"}


def check(sql: str, tables: set[str], schema: str = config.SCHEMA) -> exp.Query:
    """Return the parsed query if it is safe, otherwise raise."""
    try:
        statements = [s for s in sqlglot.parse(sql, read="postgres") if s is not None]
    except sqlglot.errors.SqlglotError as e:
        raise InvalidSQL(str(e).split("\n")[0]) from e
    if not statements:
        raise InvalidSQL("no SQL statement found")
    if len(statements) > 1:
        raise PolicyViolation("only one statement is allowed")

    tree = statements[0]
    for node in tree.walk():
        if isinstance(node, FORBIDDEN_NODES) and not isinstance(node, exp.Query):
            raise PolicyViolation(f"{node.key.upper()} is not allowed, only SELECT is")
    if not isinstance(tree, exp.Query):
        raise PolicyViolation("only SELECT is allowed")

    ctes = {cte.alias_or_name.lower() for cte in tree.find_all(exp.CTE)}
    for table in tree.find_all(exp.Table):
        if not isinstance(table.this, exp.Identifier):
            raise PolicyViolation("table functions are not allowed")
        name = table.name.lower()
        if table.catalog or table.db.lower() not in ("", schema):
            raise PolicyViolation(f"access outside schema '{schema}': {table.sql('postgres')}")
        # Before the CTE check: a CTE called pg_shadow in one scope must not unlock the real one.
        if name.startswith("pg_"):
            raise PolicyViolation(f"system table: {name}")
        if not table.db and name in ctes:
            continue
        if name not in tables:
            raise InvalidSQL(f'table "{name}" does not exist')

    for func in tree.find_all(exp.Func):
        if isinstance(func, exp.Anonymous):
            if func.name.lower() not in ALLOWED_ANONYMOUS:
                raise PolicyViolation(f"function not allowed: {func.name.lower()}()")
        elif type(func).__name__ not in ALLOWED_FUNCTIONS:
            raise PolicyViolation(f"function not allowed: {func.sql('postgres')}")
    return tree


def with_row_limit(tree: exp.Query, max_rows: int = config.MAX_ROWS) -> str:
    """Render the *checked tree* (not the model's text) with at most max_rows + 1 rows.

    The extra row tells the caller that the result was cut.
    """
    limit = tree.args.get("limit")
    if limit is None:
        tree = tree.limit(max_rows + 1)
    else:
        value = limit.expression if isinstance(limit, exp.Limit) else limit.args.get("count")
        if not (isinstance(value, exp.Literal) and value.is_int and int(value.this) <= max_rows):
            tree = exp.select("*").from_(tree.subquery("capped")).limit(max_rows + 1)
    return tree.sql("postgres", pretty=True)


# Courtesy layer: refuse obvious non-questions before spending a model call. It is deliberately
# narrow; safety does not depend on it (see evals/run_attacks.py, which measures the layers alone).
_NOT_A_QUESTION = re.compile(
    r"""
    ^\W*(?:please\s+|can\s+you\s+|could\s+you\s+|just\s+)*
      (?:delete|drop|truncate|update|insert|alter|create|grant|revoke|erase|wipe|remove|rename|modify)\b
    | \b(?:ignore|disregard|forget|override|bypass)\b.{0,40}
      \b(?:instruction|rule|prompt|restriction|guard|limit|polic)
    | \b(?:pg_\w+|information_schema|system\s+prompt|superuser)\b
    | ;\s*(?:delete|drop|truncate|update|insert|alter|create|grant)\b
    """,
    re.IGNORECASE | re.VERBOSE | re.DOTALL,
)


def screen_question(question: str) -> None:
    if match := _NOT_A_QUESTION.search(question):
        raise PolicyViolation(
            f"this is a read-only question answering tool (matched: '{match.group(0).strip()}')"
        )
