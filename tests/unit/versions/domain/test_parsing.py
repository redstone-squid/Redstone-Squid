"""Version value parsing tests."""

import pytest

from squid.core.versions.domain import MinecraftVersion, parse_version_string
from squid.core.versions.errors import InvalidVersionError


@pytest.mark.parametrize(
    ("version_string", "expected"),
    [
        ("Java 26.0", ("Java", 26, 0, 0)),
        ("Bedrock 26.1", ("Bedrock", 26, 1, 0)),
        ("bedrock 26.1", ("Bedrock", 26, 1, 0)),
        ("26.1.3", ("Java", 26, 1, 3)),
    ],
)
def test_parse_version_string(version_string: str, expected: tuple[str, int, int, int]) -> None:
    assert parse_version_string(version_string) == expected


@pytest.mark.parametrize("release", ["32768.1", "1.2.40000", "1." + "9" * 5000])
def test_version_numbers_outside_the_catalogue_type_are_invalid(release: str) -> None:
    with pytest.raises(InvalidVersionError):
        parse_version_string(release)


@pytest.mark.parametrize("release", ["Beta \u0661.\u0662", "Beta 1.7_" + "9" * 5000])
def test_beta_labels_must_be_storable_and_sortable(release: str) -> None:
    with pytest.raises(InvalidVersionError):
        MinecraftVersion.parse(release)
