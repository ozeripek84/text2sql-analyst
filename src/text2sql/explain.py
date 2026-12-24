"""Explain a query by reading the query itself.

The explanation comes from the parsed SQL that was executed, not from the model, so it cannot
describe something different from what ran.
"""

from dataclasses import dataclass, field

from sqlglot import exp

from text2sql.knowledge import Knowledge


@dataclass
class Explanation:
    tables: list[str] = field(default_factory=list)
    filters: list[str] = field(default_factory=list)
    grouped_by: list[str] = field(default_factory=list)
    assumptions: list[str] = field(default_factory=list)


def explain(tree: exp.Query, knowledge: Knowledge, truncated: bool = False) -> Explanation:
    ctes = {c.alias_or_name.lower() for c in tree.find_all(exp.CTE)}
    used = {t.name.lower() for t in tree.find_all(exp.Table)} - ctes
    tables = [t for t in knowledge.tables if t in used]

    filters, grouped = [], []
    for clause in tree.find_all(exp.Where, exp.Having, exp.Filter):
        condition = clause.expression if isinstance(clause, exp.Filter) else clause
        condition = condition.this
        parts = condition.flatten() if isinstance(condition, exp.And) else [condition]
        filters += [p.sql("postgres") for p in parts]
    for group in tree.find_all(exp.Group):
        grouped += [e.sql("postgres") for e in group.expressions]

    columns = {c.name.lower() for c in tree.find_all(exp.Column)}
    assumptions = [
        text
        for key, text in knowledge.assumptions.items()
        if key.split(".")[0] in used and key.split(".")[1] in columns
    ]
    # customer_id only matters when it is counted, not when it is a join key
    counted = {c.name.lower() for n in tree.find_all(exp.Count) for c in n.find_all(exp.Column)}
    if "customer_id" not in counted:
        note = knowledge.assumptions.get("customers.customer_id")
        assumptions = [a for a in assumptions if a != note]
    if "orders" in used and "order_status" not in columns:
        assumptions.append("Orders of every status are included, also canceled ones.")
    if truncated:
        assumptions.append("The result was long; only the first rows are shown.")
    filters, grouped = list(dict.fromkeys(filters)), list(dict.fromkeys(grouped))
    return Explanation(tables, filters, grouped, assumptions)
