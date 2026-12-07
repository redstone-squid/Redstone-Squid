from dataclasses import replace
from datetime import UTC, datetime
from unittest.mock import Mock

import anyio

from squid.core.builds.domain.expansion import ExpansionParameter
from squid.core.records.application import RecordComputationService
from squid.core.records.application.candidates import CandidateBuild
from squid.core.records.application.computation.release_history import ReleasePeriod
from squid.core.records.application.computation.snapshots import RecordSnapshot
from squid.core.records.application.measurements import metric_snapshot
from squid.core.records.application.standings import StandingHolder
from squid.core.records.domain import BuildKind, Candidate, DoorCategory, RecordCriterion
from tests.support.database import TEST_WORKER
from tests.unit.records.application.test_live import branch, family, fixed


def source(build: int, day: int | None, volume: int, *versions: int) -> CandidateBuild:
    return CandidateBuild(
        BuildKind.DOOR,
        Candidate(build, datetime(2026, 1, day, tzinfo=UTC) if day else None, volume),
        frozenset(versions),
        (),
        (),
        door=DoorCategory((), (), "2x2", (), "Door"),
        door_opening=(2, 2, 1),
    )


def smallest(*sources: CandidateBuild, all_time: bool = False) -> list[ReleasePeriod]:
    snapshot = RecordSnapshot(
        kind=BuildKind.DOOR,
        captured_at=datetime.now(UTC),
        version_ids=(None,),
        bedrock_version_ids=frozenset({8}),
        rules_revision_id=1,
        requested=(),
        sources=sources,
        full=True,
    )
    return [
        row
        for row in RecordComputationService(
            uow_factory=Mock(), compute_limiter=anyio.CapacityLimiter(1), actor=TEST_WORKER.effective
        )
        .compute_snapshot(snapshot)
        .release_periods
        if row.criterion is RecordCriterion.SMALLEST and (row.releases is None) == all_time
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


def test_undated_winners_only_appear_in_current_standings_and_ties_keep_the_period() -> None:
    rows = smallest(source(1, 1, 30, 1), source(2, 2, 30, 1), source(3, None, 15, 1))
    past, current = sorted(rows, key=lambda row: row.current)
    assert (past.held_from.day if past.held_from else None, past.held_until) == (1, None)
    assert past.outcome.holders == (StandingHolder(1, {"volume": 30, "timing": None}),)
    assert current.outcome.holders == (StandingHolder(3, {"volume": 15, "timing": None}),)
    assert current.outcome.ties == ()
    assert current.outcome.history_complete is False
    assert current.current
    assert current.held_from is None


def test_all_time_periods_follow_every_build_without_release_runs() -> None:
    rows = smallest(source(1, 1, 40, 1), source(2, 2, 30, 2), all_time=True)
    current = [row for row in rows if row.current]
    assert [row.outcome.holders[0].build_id for row in current] == [2]
    assert [(row.held_from.day, row.held_until.day if row.held_until else None) for row in rows if row.held_from] == [
        (1, 2),
        (2, None),
    ]


def test_dual_edition_build_only_competes_in_matching_release_ids() -> None:
    rows = smallest(replace(source(1, 1, 40, 1, 8), editions=frozenset({"Java", "Bedrock"})))
    assert {(r.edition, r.releases) for r in rows} == {("Java", ((1, 2),)), ("Bedrock", ((8, 9),))}


def test_family_frontier_current_matches_live_configuration_standings() -> None:
    base = replace(fixed(), door=DoorCategory((), (), "6x3", (), "Door"), version_ids=frozenset({1}))
    expandable = replace(
        family(branch("10", "1"), branch("10", "1")),
        door=DoorCategory((), (), "variable", (), "Door"),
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
    service = RecordComputationService(
        uow_factory=Mock(), compute_limiter=anyio.CapacityLimiter(1), actor=TEST_WORKER.effective
    )
    records = {record.criterion: record for record in service.compute_snapshot(snapshot).records if record.version_id}
    for period in service.compute_snapshot(snapshot).release_periods:
        if not period.current or period.releases is None:
            continue
        record = records[period.criterion]
        candidates = {c.build_id: c for c in record.category.candidates}
        assert period.outcome.holders == tuple(
            StandingHolder(build, metric_snapshot(record, candidates[build])) for build in record.resolution.holder_ids
        )
        assert set(period.outcome.gaps) == set(record.resolution.gaps)
        assert period.outcome.ties == record.resolution.tied_ids
        assert period.outcome.history_complete is record.history_complete
        if record.frontier is not None:
            assert period.outcome.frontier is not None
            assert period.outcome.frontier.points == record.frontier.points


def test_undated_frontier_holder_leaves_history_incomplete() -> None:
    # Build 2 has no timing, but its volume still earns the smallest point.
    dated = replace(
        fixed(),
        door=DoorCategory((), (), "2x2", (), "Door"),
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
    periods = (
        RecordComputationService(
            uow_factory=Mock(), compute_limiter=anyio.CapacityLimiter(1), actor=TEST_WORKER.effective
        )
        .compute_snapshot(snapshot)
        .release_periods
    )
    frontier = next(
        period
        for period in periods
        if period.criterion is RecordCriterion.FRONTIER and period.current and period.releases
    )
    assert 2 in {holder.build_id for holder in frontier.outcome.holders}
    assert frontier.outcome.history_complete is False
