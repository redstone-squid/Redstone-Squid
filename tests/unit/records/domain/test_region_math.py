"""Exact partitions agree with direct arithmetic, including endpoints and tails."""

from fractions import Fraction

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from squid.core.builds.domain.expansion_math import ExpressionParser, Polynomial
from squid.core.records.domain.regions.math import (
    ArithmeticBudget,
    RegionArithmeticError,
    RegionLimitError,
    SignInterval,
    integer_sign_intervals,
    polynomial_phases,
)

PARSER = ExpressionParser(("n",))


@given(st.lists(st.fractions(min_value=-20, max_value=20, max_denominator=12), min_size=1, max_size=4))
@settings(max_examples=150)
def test_sign_partition_matches_direct_evaluation(coefficients: list[Fraction]) -> None:
    polynomial = Polynomial.create(("n",), {(i,): value for i, value in enumerate(coefficients)})
    intervals = integer_sign_intervals(polynomial, minimum=-40, maximum=50)
    represented = {}
    for interval in intervals:
        assert interval.maximum is not None
        for value in range(interval.minimum, interval.maximum + 1):
            assert value not in represented
            represented[value] = interval.sign
    assert set(represented) == set(range(-40, 51))
    for value, sign in represented.items():
        result = polynomial.evaluate((value,))
        assert sign == (result > 0) - (result < 0)
    tail = integer_sign_intervals(polynomial, minimum=-40)
    for value in (*range(-40, 51), 10**6):
        interval = next(i for i in tail if i.minimum <= value and (i.maximum is None or value <= i.maximum))
        result = polynomial.evaluate((value,))
        assert interval.sign == (result > 0) - (result < 0)


def test_huge_crossover_uses_bounded_search() -> None:
    root = 10**60
    budget = ArithmeticBudget(5000)
    polynomial = PARSER.polynomial(f"n-{root}")
    assert integer_sign_intervals(polynomial, budget=budget) == (
        SignInterval(1, root - 1, -1),
        SignInterval(root, root, 0),
        SignInterval(root + 1, None, 1),
    )
    assert budget.remaining > 4000


def test_limits_are_explicit() -> None:
    with pytest.raises(RegionLimitError, match="residue"):
        polynomial_phases(PARSER.formula("ceil(n/129)"))
    with pytest.raises(RegionLimitError, match="work allowance"):
        integer_sign_intervals(PARSER.polynomial("n^3-10000000"), budget=ArithmeticBudget(1))
    with pytest.raises(RegionArithmeticError, match="one variable"):
        integer_sign_intervals(ExpressionParser(("x", "y")).polynomial("x+y"))
