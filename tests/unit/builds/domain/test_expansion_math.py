import pytest
from hypothesis import given
from hypothesis import strategies as st

from squid.core.builds.domain.expansion_math import ExpressionError, ExpressionParser, substitute_formula


@given(st.integers(1, 10000), st.integers(1, 10000), st.integers(1, 10000))
def test_product_matches_integer_arithmetic(x: int, y: int, z: int) -> None:
    formula = ExpressionParser(("x", "y", "z")).polynomial("(x+3)(y+3)(z+1)")
    assert formula.evaluate((x, y, z)) == (x + 3) * (y + 3) * (z + 1)


@pytest.mark.parametrize(
    "source",
    ["__import__('os')", "1/0", "n**100", "(" * 200 + "n" + ")" * 200],
)
def test_reject_unsupported_or_unbounded_expressions(source: str) -> None:
    with pytest.raises(ExpressionError):
        ExpressionParser(("n",)).formula(source)


def test_domain_comparisons_and_congruences() -> None:
    predicate = ExpressionParser(("n",)).predicate("(5 < n <= 8 or n > 15); not n % 2 = 1")
    assert [n for n in range(1, 20) if predicate.evaluate((n,))] == [6, 8, 16, 18]


@given(st.integers(-(10**40), 10**40), st.integers(1, 100))
def test_rounding_is_exact_for_signed_large_rationals(n: int, denominator: int) -> None:
    parser = ExpressionParser(("n",))
    assert parser.formula(f"floor(n/{denominator})").evaluate((n,)) == n // denominator
    assert parser.formula(f"ceil(n/{denominator})").evaluate((n,)) == -(-n // denominator)
    assert parser.formula(f"ceiling(n/{denominator})").evaluate((n,)) == -(-n // denominator)


@pytest.mark.parametrize("source", ["(x+3)(y+3)", "ceil(x/2)+floor(y/3)", "floor(ceil(x/2)/3)*y"])
def test_substitution_preserves_polynomials_and_rounding(source: str) -> None:
    original = ExpressionParser(("x", "y")).formula(source)
    target = ExpressionParser(("width",))
    translated = substitute_formula(
        original, (target.polynomial("2width+1"), target.polynomial("3")), variables=("width",)
    )
    for width in range(-10, 11):
        assert translated.evaluate((width,)) == original.evaluate((2 * width + 1, 3))
