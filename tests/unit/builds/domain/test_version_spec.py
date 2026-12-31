import pytest

from squid.core.builds.domain.version_spec import EditionSpec, VersionRange, VersionSpec
from squid.core.versions.domain import MinecraftVersion, ReleaseCatalogue
from squid.core.versions.errors import InvalidVersionError

RELEASES = tuple(
    MinecraftVersion.parse(label)
    for label in ("Java Beta 1.7.3", "Java 1.20.0", "Java 1.20.4", "Java 1.21.0", "Bedrock 1.20.0")
)


def test_open_and_closed_claims_keep_their_meaning_when_the_catalogue_grows() -> None:
    declaration = VersionSpec.from_json(
        {
            "java": {"include": [{"from": "1.20.0"}], "exclude": [{"from": "1.20.4", "to": "1.21.0"}]},
            "bedrock": {"include": [{"from": "1.20.0", "to": "1.20.0"}]},
        }
    )
    assert declaration.resolve((*RELEASES, MinecraftVersion.parse("Java 1.22"))) == (
        "Java 1.20.0",
        "Java 1.22.0",
        "Bedrock 1.20.0",
    )


@pytest.mark.parametrize(
    "claim",
    [
        VersionRange.model_validate({"from": "Beta 1.7.3", "to": "1.20.0"}),
        VersionRange.model_validate({"from": "1.21.0", "to": "1.20.0"}),
        VersionRange.model_validate({"from": "1.23.0"}),
    ],
)
def test_unknown_reversed_and_cross_series_bounds_are_rejected(claim: VersionRange) -> None:
    with pytest.raises(InvalidVersionError):
        VersionSpec(java=EditionSpec(include=(claim,))).resolve(RELEASES)


@pytest.mark.parametrize(
    ("text", "expected", "understood"),
    [
        ("java 1.20~1.21, !Java 1.21+", "Java 1.20.0 \u2013 1.21.0, !1.21.0+", True),
        ("1.20.4, Bedrock 1.20", "Java 1.20.4; Bedrock 1.20.0", True),
        ("Beta 1.7.3", "Java Beta 1.7.3", True),
        ("Bedrock", "Bedrock", True),
        ("", "Java", True),
        ("1.20.4, some snapshot", "Java 1.20.4", False),
        ("Java and Bedrock", "Java; Bedrock", False),
        ("1.21-1.20", "Java", False),
    ],
)
def test_wording_is_read_as_far_as_the_catalogue_allows(text: str, expected: str, understood: bool) -> None:
    declaration, complete = VersionSpec.read(text, "Java", ReleaseCatalogue(RELEASES))
    assert (str(declaration).replace("\n", "; "), complete) == (expected, understood)
