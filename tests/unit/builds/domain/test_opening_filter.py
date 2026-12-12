import pytest

from squid.core.builds.domain import DoorOpeningFilter
from squid.core.errors import ValidationError

SAMPLE = [(width, height, depth) for width in range(1, 9) for height in range(1, 9) for depth in (1, 2)]


@pytest.mark.parametrize(
    ("expression", "expected"),
    [
        ("3x3", {(3, 3, 1), (3, 3, 2)}),
        ("3-4 x 2", {(3, 2, 1), (4, 2, 1), (3, 2, 2), (4, 2, 2)}),
        ("nx(n+1)x1, n<3", {(1, 2, 1), (2, 3, 1)}),
        ("wide, any x 1 x 1", {(width, 1, 1) for width in range(2, 9)}),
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


@pytest.mark.parametrize("expression", ["3", "nxn, n>5, n<3"])
def test_malformed_expressions_are_rejected(expression: str) -> None:
    with pytest.raises(ValidationError):
        DoorOpeningFilter.parse(expression)
