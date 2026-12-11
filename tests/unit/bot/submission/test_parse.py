"""Discord submission dimension inputs."""

import pytest

from squid.bot.submission.parse import parse_dimensions


@pytest.mark.parametrize("separator", ["x", "X", "\N{MULTIPLICATION SIGN}", "*"])
def test_accepts_common_dimension_separators(separator: str) -> None:
    assert parse_dimensions(f"5 {separator} ?") == (5, None, None)
    assert parse_dimensions(f"5 {separator} 7 {separator} 4") == (5, 7, 4)


@pytest.mark.parametrize("value", ["5", "1x2x3x4", "5x", "5xseveral"])
def test_rejects_incomplete_or_extra_dimensions(value: str) -> None:
    with pytest.raises(ValueError, match=r"Enter width|Each dimension"):
        parse_dimensions(value)
