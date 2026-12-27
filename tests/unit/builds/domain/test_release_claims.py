import pytest

from squid.core.builds.domain.release_claims import BuildCompatibility, EditionClaims, ReleaseClaim
from squid.core.versions.domain import MinecraftVersion, ReleaseCatalogue
from squid.core.versions.errors import InvalidVersionError

RELEASES = tuple(
    MinecraftVersion.parse(label)
    for label in ("Java Beta 1.7.3", "Java 1.20.0", "Java 1.20.4", "Java 1.21.0", "Bedrock 1.20.0")
)


def test_open_and_closed_claims_keep_their_meaning_when_the_catalogue_grows() -> None:
    declaration = BuildCompatibility(
        (
            EditionClaims(
                "Java", (ReleaseClaim("from", "1.20.0"), ReleaseClaim("between", "1.20.4", "1.21.0", exclude=True))
            ),
            EditionClaims("Bedrock", (ReleaseClaim("exact", "1.20.0"),)),
        )
    )
    assert declaration.resolve((*RELEASES, MinecraftVersion.parse("Java 1.22"))) == (
        "Java 1.20.0",
        "Java 1.22.0",
        "Bedrock 1.20.0",
    )


@pytest.mark.parametrize(
    "claim",
    [
        ReleaseClaim("between", "Beta 1.7.3", "1.20.0"),
        ReleaseClaim("between", "1.21.0", "1.20.0"),
        ReleaseClaim("from", "1.23.0"),
    ],
)
def test_unknown_reversed_and_cross_series_bounds_are_rejected(claim: ReleaseClaim) -> None:
    with pytest.raises(InvalidVersionError):
        BuildCompatibility((EditionClaims("Java", (claim,)),)).resolve(RELEASES)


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
    declaration, complete = BuildCompatibility.read(text, "Java", ReleaseCatalogue(RELEASES))
    assert ("; ".join(map(str, declaration.editions)), complete) == (expected, understood)
