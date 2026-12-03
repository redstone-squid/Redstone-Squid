from datetime import UTC, datetime

from squid.core.builds.domain.compatibility import CompatibilityRun, VersionCompatibility
from squid.core.versions.domain import MinecraftVersion, ReleaseCatalogue

CATALOGUE = ReleaseCatalogue(MinecraftVersion("Java", 1, 21, patch) for patch in range(6))


def test_runs_group_shared_evidence_and_split_where_it_differs() -> None:
    evidence = [
        VersionCompatibility("Java 1.21.0", "attested"),
        VersionCompatibility("Java 1.21.2", "assumed", "Java 1.21.0"),
        VersionCompatibility("Java 1.21.1", "assumed", "Java 1.21.0"),
        VersionCompatibility("Java 1.21.3", "assumed", "Java 1.21.0"),
        VersionCompatibility("Java 1.21.4", "incompatible"),
        VersionCompatibility("Java 1.21.5", "assumed", "Java 1.21.0"),
    ]

    runs = CompatibilityRun.group(evidence, CATALOGUE)

    assert [(str(run.releases), run.origin) for run in runs] == [
        ("Java 1.21.0", "attested"),
        ("Java 1.21.1 \u2013 1.21.3", "assumed"),
        ("Java 1.21.4", "incompatible"),
        ("Java 1.21.5", "assumed"),
    ]


def test_reports_from_one_day_share_a_run_with_the_latest_time() -> None:
    morning, evening = datetime(2026, 1, 14, 9, tzinfo=UTC), datetime(2026, 1, 14, 21, tzinfo=UTC)
    evidence = [
        VersionCompatibility("Java 1.21.0", "attested", reported_at=morning, reported_by="SB"),
        VersionCompatibility("Java 1.21.1", "attested", reported_at=evening, reported_by="SB"),
        VersionCompatibility(
            "Java 1.21.2", "attested", reported_at=datetime(2026, 1, 15, tzinfo=UTC), reported_by="SB"
        ),
    ]

    runs = CompatibilityRun.group(evidence, CATALOGUE)

    assert [(str(run.releases), run.reported_at) for run in runs] == [
        ("Java 1.21.0 \u2013 1.21.1", evening),
        ("Java 1.21.2", datetime(2026, 1, 15, tzinfo=UTC)),
    ]
