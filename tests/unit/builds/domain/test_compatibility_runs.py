from datetime import UTC, datetime

from squid.core.builds.domain.compatibility import (
    CompatibilityEvidence,
    CompatibilityResult,
    CompatibilityRun,
    VersionCompatibility,
)
from squid.core.builds.domain.release_claims import BuildCompatibility, EditionClaims
from squid.core.versions.domain import MinecraftVersion, ReleaseCatalogue

CATALOGUE = ReleaseCatalogue(MinecraftVersion("Java", 1, 21, patch) for patch in range(6))


def test_runs_join_releases_with_the_same_result_and_keep_assumptions_apart() -> None:
    evidence = [
        VersionCompatibility("Java 1.21.0", "attested"),
        VersionCompatibility("Java 1.21.1", "submission_date"),
        VersionCompatibility("Java 1.21.3", "assumed", "Java 1.21.0"),
        VersionCompatibility("Java 1.21.2", "assumed", "Java 1.21.0"),
        VersionCompatibility("Java 1.21.4", "incompatible"),
        VersionCompatibility("Java 1.21.5", "assumed", "Java 1.21.0"),
    ]

    runs = CompatibilityRun.group(evidence, CATALOGUE)

    assert [(str(run.releases), run.result) for run in runs] == [
        ("Java 1.21.0 \u2013 1.21.1", CompatibilityResult.WORKS),
        ("Java 1.21.2 \u2013 1.21.3", CompatibilityResult.ASSUMED),
        ("Java 1.21.4", CompatibilityResult.FAILS),
        ("Java 1.21.5+", CompatibilityResult.ASSUMED),
    ]
    assert [(str(part.releases), part.origin) for part in runs[0].evidence] == [
        ("Java 1.21.0", "attested"),
        ("Java 1.21.1", "submission_date"),
    ]


def test_server_only_results_form_their_own_runs() -> None:
    evidence = [
        VersionCompatibility("Java 1.21.0", "attested"),
        VersionCompatibility("Java 1.21.1", "attested", server_key="paper", server_only=True),
    ]

    runs = CompatibilityRun.group(evidence, CATALOGUE)

    assert [(str(run.releases), run.only_on) for run in runs] == [("Java 1.21.0", None), ("Java 1.21.1", "paper")]


def test_evidence_groups_by_what_it_says() -> None:
    morning, evening = datetime(2026, 1, 14, 9, tzinfo=UTC), datetime(2026, 1, 14, 21, tzinfo=UTC)
    evidence = [
        VersionCompatibility("Java 1.21.3", "declared", "Java 1.21.3"),
        VersionCompatibility("Java 1.21.4", "declared", "Java 1.21.4"),
        VersionCompatibility("Java 1.21.0", "attested", reported_at=morning, reported_by="SB"),
        VersionCompatibility("Java 1.21.1", "attested", reported_at=evening, reported_by="SB"),
        VersionCompatibility(
            "Java 1.21.2", "attested", reported_at=datetime(2026, 1, 15, tzinfo=UTC), reported_by="SB"
        ),
    ]

    parts = CompatibilityEvidence.group(evidence, CATALOGUE)

    assert [(str(part.releases), part.reported_at) for part in parts] == [
        ("Java 1.21.0 \u2013 1.21.1", evening),
        ("Java 1.21.2", datetime(2026, 1, 15, tzinfo=UTC)),
        ("Java 1.21.3 \u2013 1.21.4", None),
    ]


def test_a_build_works_from_its_release_until_an_exclusion_or_failure() -> None:
    declaration = BuildCompatibility((EditionClaims("Java"),)).with_default_release(CATALOGUE, "Java 1.21.1")

    assert declaration.working_releases(CATALOGUE, fails=["Java 1.21.3"]) == ["Java 1.21.1", "Java 1.21.2"]
    excluded = BuildCompatibility((EditionClaims.of_span("Java", "1.21.1", "1.21.2"),))
    assert excluded.working_releases(CATALOGUE, works=["Java 1.21.4"]) == [
        "Java 1.21.1",
        *(str(release) for release in CATALOGUE if release.patch >= 4),
    ]
    newest = BuildCompatibility((EditionClaims("Java"),)).with_default_release(CATALOGUE)
    assert [str(span) for span in CATALOGUE.ranges(newest.working_releases(CATALOGUE))] == [
        f"{CATALOGUE.newest('Java')}+"
    ]


def test_ranges_read_as_written_until_a_result_extends_them() -> None:
    def stated(text: str, **reported: list[str]) -> list[str]:
        declaration = BuildCompatibility((EditionClaims.parse("Java", text, CATALOGUE),))
        working = declaration.working_releases(CATALOGUE, **reported)
        spans = declaration.stated_ranges(CATALOGUE, working, works=reported.get("works", ()))
        return [str(span) for span in spans]

    assert stated("1.21.1") == ["Java 1.21.1+"]
    assert stated("1.21.0-1.21.2") == ["Java 1.21.0 \u2013 1.21.2"]
    assert stated("1.21.0 - 1.21.5") == ["Java 1.21.0 \u2013 1.21.5"]
    assert stated("1.21.0-1.21.1, 1.21.3+") == ["Java 1.21.0 \u2013 1.21.1", "Java 1.21.3+"]
    assert stated("1.21.0, 1.21.3") == ["Java 1.21.0", "Java 1.21.3+"]
    assert stated("1.21.0-1.21.2", fails=["Java 1.21.1"]) == ["Java 1.21.0", "Java 1.21.2"]
    assert stated("1.21.0-1.21.1", works=["Java 1.21.4"]) == ["Java 1.21.0 \u2013 1.21.1", "Java 1.21.4+"]
