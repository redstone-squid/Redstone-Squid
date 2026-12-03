import pytest

from squid.core.builds.domain import DoorOpeningFilter
from squid.core.errors import ValidationError

SAMPLE = [(width, height, depth) for width in range(1, 9) for height in range(1, 9) for depth in (1, 2)]


@pytest.mark.parametrize(
    ("expression", "expected"),
    [
        ("3x3", {(3, 3, 1), (3, 3, 2)}),
        ("3\N{MULTIPLICATION SIGN}3\N{MULTIPLICATION SIGN}2", {(3, 3, 2)}),
        ("3-4 x 2", {(3, 2, 1), (4, 2, 1), (3, 2, 2), (4, 2, 2)}),
        ("7+x7+x1", {(7, 7, 1), (7, 8, 1), (8, 7, 1), (8, 8, 1)}),
        ("nxnx1, n>=7", {(7, 7, 1), (8, 8, 1)}),
        ("nxn x 2, 2<=n<3", {(2, 2, 2)}),
        ("nx(n+1)x1, n<3", {(1, 2, 1), (2, 3, 1)}),
        ("nx(n\N{MINUS SIGN}1)x1, n\N{LESS-THAN OR EQUAL TO}3", {(2, 1, 1), (3, 2, 1)}),
        ("(2n+1) x 1 x 1", {(1, 1, 1), (3, 1, 1), (5, 1, 1), (7, 1, 1)}),
        ("wide, any x 1 x 1", {(width, 1, 1) for width in range(2, 9)}),
        ("square, 7+x any x 1", {(7, 7, 1), (8, 8, 1)}),
        ("tall, 1x3+x2", {(1, height, 2) for height in range(3, 9)}),
        ("nxmx1, n=2, m=1", {(2, 1, 1)}),
    ],
)
def test_an_expression_keeps_the_openings_it_describes(expression: str, expected: set[tuple[int, int, int]]) -> None:
    opening = DoorOpeningFilter.parse(expression)
    assert {size for size in SAMPLE if opening.contains(size)} == expected


def test_a_flippable_opening_also_matches_turned_around() -> None:
    opening = DoorOpeningFilter.parse("nx(n+1)")
    assert not opening.contains((4, 3, 1))
    assert opening.contains((4, 3, 1), flippable=True)
    assert not DoorOpeningFilter.parse("3x3").contains((3, 4, 1), flippable=True)


def test_an_empty_expression_keeps_everything() -> None:
    assert DoorOpeningFilter.parse("  ").is_any
    assert not DoorOpeningFilter.parse("wide").is_any


@pytest.mark.parametrize(
    ("expression", "problem"),
    [
        ("3", "Expected a size"),
        ("3x3x3x3", "optionally a depth"),
        ("n^2xn", "one variable"),
        ("n+mxn", "one variable"),
        ("(n/2)x3", "whole numbers"),
        ("nxn, n>5, n<3", "No value of n"),
        ("nxn, n!=3", "Write limits"),
        ("nxn, k>2", "no side uses it"),
        ("3x3, n>2", "no side uses it"),
        ("3x3, 3x4", "Expected a size"),
        ("n" * 200, "under 128"),
    ],
)
def test_a_malformed_expression_says_what_is_wrong(expression: str, problem: str) -> None:
    with pytest.raises(ValidationError, match=problem):
        DoorOpeningFilter.parse(expression)
