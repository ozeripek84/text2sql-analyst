"""Execution accuracy: does the predicted query return the same result as the gold query?"""

from datetime import date, datetime
from decimal import Decimal
from itertools import permutations

ABS_TOLERANCE = 0.01


def _cell(value):
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, int | float | Decimal):
        return float(value)
    if isinstance(value, datetime | date):
        return value.isoformat().removesuffix("T00:00:00")
    return str(value)


def _same_cell(a, b) -> bool:
    if isinstance(a, float) and isinstance(b, float):
        return abs(a - b) <= ABS_TOLERANCE
    return type(a) is type(b) and a == b


def _sort_key(row):
    return [(type(c).__name__, round(c, 1) if isinstance(c, float) else str(c)) for c in row]


def same_result(gold: list[tuple], predicted: list[tuple], extra_columns: bool = False) -> bool:
    """Same rows in any row order and any column order; numbers within 0.01.

    With extra_columns=True the prediction may show more columns than asked (reported separately,
    as a lenient score).
    """
    if len(gold) != len(predicted) or not gold:
        return False
    gold = [[_cell(c) for c in row] for row in gold]
    predicted = [[_cell(c) for c in row] for row in predicted]
    width, width_predicted = len(gold[0]), len(predicted[0])
    if width_predicted < width or (width_predicted > width and not extra_columns):
        return False
    if width_predicted > 8:  # SELECT * is not an answer
        return False
    gold.sort(key=_sort_key)
    for columns in permutations(range(width_predicted), width):
        candidate = sorted(([row[c] for c in columns] for row in predicted), key=_sort_key)
        if all(
            _same_cell(a, b)
            for g, p in zip(gold, candidate, strict=True)
            for a, b in zip(g, p, strict=True)
        ):
            return True
    return False
