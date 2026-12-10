import pytest

from squid.core.builds.domain.release_claims import BuildCompatibility, EditionClaims, ReleaseClaim
from squid.core.versions.domain import MinecraftVersion
from squid.core.versions.errors import InvalidVersionError

RELEASES = tuple(
    MinecraftVersion.parse(label)
    for label in ("Java Beta 1.7.3", "Java 1.20.0", "Java 1.20.4", "Java 1.21.0", "Bedrock 1.20.0")
)


def test_an_edition_alone_does_not_declare_a_release() -> None:
    declaration = BuildCompatibility.from_json({"editions": [{"edition": "Bedrock"}]})
    assert declaration.editions == (EditionClaims("Bedrock"),)
    assert declaration.resolve(RELEASES) == ()
    assert BuildCompatibility.from_json(declaration.to_json()) == declaration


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


@pytest.mark.parametrize("editions", [[], [{"edition": "Java"}, {"edition": "Java"}], [{"edition": "other"}]])
def test_invalid_editions_are_rejected(editions: object) -> None:
    with pytest.raises(InvalidVersionError):
        BuildCompatibility.from_json({"editions": editions})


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


def test_beta_claims_stay_within_beta() -> None:
    build = BuildCompatibility((EditionClaims("Java", (ReleaseClaim("from", "Beta 1.7.3"),)),))
    assert build.resolve(RELEASES) == ("Java Beta 1.7.3",)


def test_legacy_migration_preserves_ranges_declarations_and_report_editions() -> None:
    build = BuildCompatibility.from_legacy(
        "1.20+, !1.21+", ("Java Beta 1.7.3",), RELEASES, reported_versions=["Bedrock 1.20.0"]
    )
    assert build.editions == (
        EditionClaims(
            "Java",
            (
                ReleaseClaim("from", "1.20.0"),
                ReleaseClaim("from", "1.21.0", exclude=True),
                ReleaseClaim("exact", "Beta 1.7.3"),
            ),
        ),
        EditionClaims("Bedrock"),
    )
    assert build.resolve(RELEASES) == ("Java Beta 1.7.3", "Java 1.20.0", "Java 1.20.4")
    assert BuildCompatibility.from_legacy("1.20", (), RELEASES).resolve(RELEASES) == ("Java 1.20.0", "Java 1.20.4")


def test_legacy_fallback_does_not_turn_server_only_evidence_into_general_compatibility() -> None:
    assert BuildCompatibility.from_legacy(None, (), RELEASES).editions == (EditionClaims("Java"),)
    assert BuildCompatibility.from_legacy("server-only:hub:Bedrock 1.20.0", (), RELEASES).editions == (
        EditionClaims("Bedrock"),
    )


def test_preserving_legacy_rows_keeps_the_release_after_an_exclusion_assumed() -> None:
    declaration = BuildCompatibility.from_legacy(
        "Java 1.20+, !1.20.4", ("Java 1.20.0",), RELEASES, preserve_declared=True
    )
    assert declaration.editions == (
        EditionClaims("Java", (ReleaseClaim("exact", "1.20.4", exclude=True), ReleaseClaim("exact", "1.20.0"))),
    )
    assert declaration.resolve(RELEASES) == ("Java 1.20.0",)


def test_freeform_legacy_edition_claims_and_contradictory_rows_are_preserved() -> None:
    declaration = BuildCompatibility.from_legacy("Java and Bedrock", (), RELEASES, preserve_declared=True)
    assert declaration.editions == (EditionClaims("Java"), EditionClaims("Bedrock"))
    declaration = BuildCompatibility.from_legacy("Java !1.20", ("Java 1.20.4",), RELEASES, preserve_declared=True)
    assert declaration.resolve(RELEASES) == ("Java 1.20.4",)
