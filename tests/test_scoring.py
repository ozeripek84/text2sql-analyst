import sys
from datetime import datetime
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1] / "evals"))
from scoring import same_result  # noqa: E402


def test_order_of_rows_and_columns_does_not_matter():
    assert same_result([("SP", 1), ("RJ", 2)], [(2, "RJ"), (Decimal("1.00"), "SP")])


def test_numbers_have_a_small_tolerance():
    assert same_result([(Decimal("12.558702"),)], [(12.56,)])
    assert not same_result([(12.55,)], [(12.58,)])


def test_wrong_answers_are_wrong():
    assert not same_result([(1,)], [(2,)])
    assert not same_result([(1,)], [("1",)])
    assert not same_result([("a",), ("a",)], [("a",)])
    assert not same_result([], [])


def test_extra_columns_only_count_in_the_lenient_score():
    gold, predicted = [("SP",)], [("SP", 41746)]
    assert not same_result(gold, predicted)
    assert same_result(gold, predicted, extra_columns=True)


def test_dates():
    assert same_result([(datetime(2018, 1, 1),)], [("2018-01-01",)])
