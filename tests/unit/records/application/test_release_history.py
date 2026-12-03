from dataclasses import replace
from datetime import UTC, datetime
from unittest.mock import Mock

from squid.core.builds.domain.expansion import ExpansionParameter
from squid.core.records.application import RecordComputationService
from squid.core.records.application.computation.release_history import ReleasePeriod, compute_release_periods
from squid.core.records.application.computation.snapshots import RecordSnapshot
from squid.core.records.application.measurements import metric_snapshot
from squid.core.records.application.models import CandidateBuild
from squid.core.records.domain import BuildKind, Candidate, DoorCategory, RecordCriterion
from tests.unit.records.application.test_live import branch, family, fixed


def source(build: int, day: int | None, volume: int, *versions: int) -> CandidateBuild:
    return CandidateBuild(
        BuildKind.DOOR,
        Candidate(build, datetime(2026, 1, day, tzinfo=UTC) if day else None, volume),
        frozenset(versions),
        (),
        (),
        door=DoorCategory((), (), "2x2", ("Regular",), "Door"),
        door_opening=(2, 2, 1),
    )


def smallest(*sources: CandidateBuild) -> list[ReleasePeriod]:
    snapshot = RecordSnapshot(
        kind=BuildKind.DOOR,
        captured_at=datetime.now(UTC),
        version_ids=(None,),
        bedrock_version_ids=frozenset({8}),
        rules_revision_id=1,
        requested=(),
        sources=sources,
    )
    return [
        row
        for row in compute_release_periods(snapshot, RecordComputationService(uow_factory=Mock()))
        if row.criterion is RecordCriterion.SMALLEST
    ]


def test_releases_diverge_then_share_the_same_period_again() -> None:
    rows = smallest(source(1, 1, 40, 1, 2, 4), source(2, 2, 30, 2), source(3, 3, 20, 1, 2, 4))
    assert {(r.held_from.day, r.held_until.day if r.held_until else None, r.releases) for r in rows if r.held_from} == {
        (1, 2, ((1, 3), (4, 5))),
        (2, 3, ((1, 2), (4, 5))),
        (2, 3, ((2, 3),)),
        (3, None, ((1, 3), (4, 5))),
    }
    assert len([r for r in rows if r.current]) == 1


def test_undated_winners_only_appear_in_current_standings_and_ties_split_history() -> None:
    rows = smallest(source(1, 1, 30, 1), source(2, 2, 30, 1), source(3, None, 15, 1))
    first, tie, current = sorted(rows, key=lambda row: (row.current, row.held_from.day if row.held_from else 0))
    assert first.outcome["ties"] == []
    assert tie.outcome["ties"] == [2]
    assert current.outcome["holders"] == [{"build_id": 3, "measurements": [{"volume": 15, "timing": None}]}]
    assert current.outcome["history_complete"] is False
    assert current.current
    assert current.held_from is None


def test_dual_edition_build_only_competes_in_matching_release_ids() -> None:
    rows = smallest(replace(source(1, 1, 40, 1, 8), editions=frozenset({"Java", "Bedrock"})))
    assert {(r.edition, r.releases) for r in rows} == {("Java", ((1, 2),)), ("Bedrock", ((8, 9),))}


def test_family_frontier_current_matches_live_configuration_standings() -> None:
    base = replace(fixed(), door=DoorCategory((), (), "6x3", ("Regular",), "Door"), version_ids=frozenset({1}))
    expandable = replace(
        family(branch("10", "1"), branch("10", "1")),
        door=DoorCategory((), (), "variable", ("Regular",), "Door"),
        version_ids=frozenset({1}),
    )
    unresolved = replace(
        family(parameter=ExpansionParameter(name="n", minimum=1, initial_steps=(), repeating_steps=(1,))),
        candidate=Candidate(3),
        door=expandable.door,
        version_ids=frozenset({1}),
    )
    snapshot = RecordSnapshot(
        kind=BuildKind.DOOR,
        captured_at=datetime.now(UTC),
        version_ids=(None, 1),
        rules_revision_id=1,
        requested=(),
        sources=(base, expandable, unresolved),
        full=True,
    )
    service = RecordComputationService(uow_factory=Mock())
    records = {record.criterion: record for record in service.compute_snapshot(snapshot).records if record.version_id}
    for period in compute_release_periods(snapshot, service):
        if not period.current:
            continue
        record = records[period.criterion]
        candidates = {c.build_id: c for c in record.category.candidates}
        assert period.outcome["holders"] == [
            {"build_id": build, "measurements": [metric_snapshot(record, candidates[build])]}
            for build in record.resolution.holder_ids
        ]
        assert period.outcome["gaps"] == sorted((gap.build_id, gap.field.value) for gap in record.resolution.gaps)
        assert period.outcome["ties"] == list(record.resolution.tied_ids)
        assert period.outcome["history_complete"] is record.history_complete
        if record.frontier is not None:
            assert period.outcome["points"] == [
                {"volume": p.volume, "timings": p.timings, "holders": p.holder_ids, "ties": p.tied_ids}
                for p in record.frontier.points
            ]


def test_undated_build_without_timings_leaves_frontier_history_complete() -> None:
    dated = replace(
        fixed(),
        door=DoorCategory((), (), "2x2", ("Regular",), "Door"),
        door_opening=(2, 2, 1),
        version_ids=frozenset({1}),
    )
    snapshot = RecordSnapshot(
        kind=BuildKind.DOOR,
        captured_at=datetime.now(UTC),
        version_ids=(None, 1),
        rules_revision_id=1,
        requested=(),
        sources=(dated, source(2, None, 10, 1)),
        full=True,
    )
    periods = compute_release_periods(snapshot, RecordComputationService(uow_factory=Mock()))
    frontier = next(period for period in periods if period.criterion is RecordCriterion.FRONTIER and period.current)
    assert frontier.outcome["history_complete"] is True
