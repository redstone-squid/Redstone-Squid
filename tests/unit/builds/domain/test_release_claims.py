import pytest

from squid.core.builds.domain.release_claims import BuildCompatibility, EditionClaims, ReleaseClaim
from squid.core.versions.domain import MinecraftVersion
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
