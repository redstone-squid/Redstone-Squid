from collections.abc import Sequence
from dataclasses import replace
from datetime import UTC, datetime
from typing import override
from unittest.mock import MagicMock, create_autospec

import anyio
import pytest

from squid.core.actors import AnonymousActor, WorkerActor
from squid.core.builds.application.queries import (
    BuildListFilters,
    MeasuredBuilds,
    PublicBuildDimensions,
    PublicBuildMention,
    PublicBuildStatus,
    PublicBuildSummary,
)
from squid.core.builds.domain import BuildCategory
from squid.core.builds.domain.expansion import (
    DoorParameterization,
    ExpansionBranch,
    ExpansionParameter,
    ExpansionTiming,
)
from squid.core.builds.domain.release_claims import BuildCompatibility, EditionClaims
from squid.core.door_ranges.application.analysis import DoorRangeQuery, RangeLabels
from squid.core.door_ranges.application.ports import (
    RangePublicationRepository,
    RangePublicationUnitOfWork,
)
from squid.core.door_ranges.application.publication import RangePublicationService
from squid.core.door_ranges.infrastructure.analyzer import SubprocessRangeAnalyzer
from squid.core.permissions.application.services import PermissionService
from squid.core.records.application import (
    PublicRecordQueryService,
    RecordComputationService,
    RecordService,
)
from squid.core.records.application.candidates import CandidateBuild, CandidateTag
from squid.core.records.application.computation.batch import ComputationBatch, RebuildSummary
from squid.core.records.application.computation.snapshots import RecordSnapshot
from squid.core.records.application.ports import (
    DoorRangeRegistry,
    PublicRecordUnitOfWork,
    RecomputeLease,
    RecordCandidateRepository,
    RecordQueryRepository,
)
from squid.core.records.application.read_models import (
    RecordHolderChange,
)
from squid.core.records.application.results import RecordHolder, RecordOutcome, TitleResult
from squid.core.records.domain import (
    BuildKind,
    Candidate,
    DoorCategory,
    RecordCriterion,
    TimingVariant,
)
from squid.core.records.domain.categories import CategoryIdentity, DoorShape
from squid.core.records.domain.models import RecordRelease, RecordTagRole
from squid.core.records.domain.regions.widths import RegionAnalysisStatus
from tests.support.catalogue import catalogue_name
from tests.support.database import TEST_WORKER
from tests.support.record_uow import FakeCandidates, FakeRuns, RecordScope


def _full(*kinds: BuildKind) -> tuple[RecomputeLease, ...]:
    return tuple(RecomputeLease(kind=kind, full=True) for kind in kinds)


class FakePublicBuilds:
    def __init__(self, summaries: Sequence[PublicBuildSummary]) -> None:
        self.summaries = {summary.id: summary for summary in summaries}
        self.requests: list[tuple[int, ...]] = []

    async def get_public_mentions(self, build_ids: Sequence[int]) -> Sequence[PublicBuildMention]:
        return tuple(PublicBuildMention.from_summary(build) for build in await self.get_public_summaries(build_ids))

    async def get_public_summaries(
        self, build_ids: Sequence[int], *, include_holding: bool = True
    ) -> Sequence[PublicBuildSummary]:
        self.requests.append(tuple(build_ids))
        return tuple(self.summaries[build_id] for build_id in build_ids if build_id in self.summaries)

    async def measured(self, filters: BuildListFilters) -> MeasuredBuilds:
        raise NotImplementedError


def _public_build(build_id: int) -> PublicBuildSummary:
    return PublicBuildSummary(
        id=build_id,
        revision=1,
        catalogue_name=catalogue_name(f"Build {build_id}"),
        given_name=None,
        status=PublicBuildStatus.APPROVED,
        category=BuildCategory.DOOR,
        dimensions=PublicBuildDimensions(width=2, height=3, depth=4),
        creators=(),
        tags=(),
        preview=None,
        compatibility=BuildCompatibility((EditionClaims("Java"),)),
        version_spec=None,
        versions=(),
        version_ranges=(),
        opening_time=None,
        closing_time=None,
        created_at=None,
        updated_at=None,
    )


def _result(*holder_build_ids: int, version_id: int | None = None) -> TitleResult:
    return TitleResult(
        2222,
        version_id,
        1,
        CategoryIdentity(DoorShape("2x3", "Door")),
        RecordCriterion.FASTEST,
        RecordOutcome(tuple(RecordHolder(id_, {}) for id_ in holder_build_ids)),
        catalogue_name=catalogue_name("Fastest 2x3 door"),
    )


def _door(
    build_id: int,
    *,
    volume: int,
    opening: int,
    restrictions: tuple[CandidateTag, ...],
    version_ids: frozenset[int] = frozenset({3}),
) -> CandidateBuild:
    return CandidateBuild(
        kind=BuildKind.DOOR,
        candidate=Candidate(
            build_id=build_id,
            completion_at=datetime(2020, 1, build_id, tzinfo=UTC),
            fixed_volume=volume,
            timing_variants=(TimingVariant((opening, 2, 3, 2, 0, 0)),),
        ),
        version_ids=version_ids,
        restrictions=restrictions,
        types=(CandidateTag(id=20, kind=RecordTagRole.TYPE, name="Regular"),),
        door_opening=(2, 2, 1),
        door=DoorCategory(
            wiring_restrictions=(),
            animated_restrictions=(),
            size="2x2",
            types=(),
            orientation="Door",
        ),
    )


async def test_build_records_follow_the_holder_for_each_release() -> None:
    holder = _door(1, volume=10, opening=4, restrictions=())
    challenger = _door(2, volume=12, opening=6, restrictions=(), version_ids=frozenset({3, 4}))
    sources = (holder, challenger)
    service = RecordComputationService(
        uow_factory=lambda: RecordScope(FakeCandidates(sources), FakeRuns()),
        compute_limiter=anyio.CapacityLimiter(1),
        actor=TEST_WORKER.effective,
    )
    snapshot = RecordSnapshot(
        rules_revision_id=1,
        kind=BuildKind.DOOR,
        version_ids=(None, 4),
        sources=sources,
        requested=(),
        captured_at=datetime.now(UTC),
    )
    release = RecordRelease(4, 1, 21, 4)
    rows = [
        r
        for _, r in await service.results(snapshot, challenger, {4: release})
        if r.criterion == RecordCriterion.SMALLEST
    ]
    for scope, outcome, holder_id, difference in ((None, "loses", 1, 2), (release, "holds", 2, 0)):
        row = next(r for r in rows if r.release == scope)
        assert row.outcome == outcome
        assert [h.build_id for h in row.current_holders] == [holder_id]
        assert next(d.difference for d in row.current_holders[0].deltas if d.metric == "volume") == difference


async def test_rebuild_computes_eager_subsets_and_all_door_base_titles() -> None:
    flush = CandidateTag(id=1, kind=RecordTagRole.RESTRICTION, name="Flush", restriction_type="wiring-placement")
    observerless = CandidateTag(id=2, kind=RecordTagRole.RESTRICTION, name="Observerless", restriction_type="component")
    candidates = FakeCandidates(
        (
            _door(1, volume=10, opening=5, restrictions=(flush, observerless)),
            _door(2, volume=12, opening=4, restrictions=(flush,)),
        )
    )
    runs = FakeRuns()
    service = RecordComputationService(
        uow_factory=lambda: RecordScope(candidates, runs),
        actor=AnonymousActor(),
        compute_limiter=anyio.CapacityLimiter(1),
    )

    summary = await service.rebuild(kinds=(BuildKind.DOOR,))

    assert summary.run_ids == (1,)
    assert summary.records == 24
    batch = runs.batches[0]
    shared = [record for record in batch.records if record.category.identity.restriction_ids == (1,)]
    first = next(record for record in shared if record.criterion is RecordCriterion.FIRST)
    smallest = next(record for record in shared if record.criterion is RecordCriterion.SMALLEST)
    fastest = next(record for record in shared if record.criterion is RecordCriterion.FASTEST)
    fastest_smallest = next(record for record in shared if record.criterion is RecordCriterion.FASTEST_SMALLEST)
    smallest_fastest = next(record for record in shared if record.criterion is RecordCriterion.SMALLEST_FASTEST)
    assert first.resolution.holder_ids == (1,)
    assert smallest.resolution.holder_ids == (1,)
    assert fastest.resolution.holder_ids == (2,)
    assert fastest_smallest.resolution.holder_ids == (1,)
    assert smallest_fastest.resolution.holder_ids == (2,)
    assert smallest.title.catalogue_name.formal.first_line == "Smallest Flush 2x2 Door"
    assert tuple(period.build_ids for period in fastest.history) == ((1,), (2,))
    assert fastest.history[0].held_until == datetime(2020, 1, 2, tzinfo=UTC)


async def test_rebuild_publishes_an_empty_extender_batch() -> None:
    runs = FakeRuns()
    service = RecordComputationService(
        uow_factory=lambda: RecordScope(FakeCandidates(()), runs),
        actor=AnonymousActor(),
        compute_limiter=anyio.CapacityLimiter(1),
    )

    summary = await service.rebuild(kinds=(BuildKind.EXTENDER,))

    assert summary.run_ids == (1,)
    assert summary.records == 0
    assert runs.batches[0].kind is BuildKind.EXTENDER
    assert runs.batches[0].records == ()


async def test_lookup_saves_a_large_exact_category_that_rebuilds_keep() -> None:
    restrictions = tuple(
        CandidateTag(
            id=index,
            kind=RecordTagRole.RESTRICTION,
            name=f"Restriction {index}",
            restriction_type="component",
        )
        for index in range(1, 10)
    )
    source = _door(1, volume=10, opening=5, restrictions=restrictions)
    candidates = FakeCandidates((source,))
    runs = FakeRuns()
    computation = RecordComputationService(
        uow_factory=lambda: RecordScope(candidates, runs),
        actor=AnonymousActor(),
        compute_limiter=anyio.CapacityLimiter(1),
    )
    service = RecordService(
        computation,
        permissions=create_autospec(PermissionService, instance=True),
        uow_factory=lambda: RecordScope(candidates, runs),
        actor=AnonymousActor(),
    )

    runs.categories_by_record[42] = (None, CategoryIdentity(DoorShape("2x2", "Door", (20,)), (1,)))
    queued = await service.restrict_record(42, frozenset(range(2, 10)))
    await computation.rebuild(kinds=(BuildKind.DOOR,))

    assert set(queued) == set(RecordCriterion)
    identity = runs.requested[BuildKind.DOOR][0]
    assert identity.restriction_ids == tuple(range(1, 10))
    titles = runs.requested_titles[identity]
    assert set(titles) == set(RecordCriterion)
    assert all("2x2" in text.catalogue_name.inline for text in titles.values())
    assert all("r[" not in text.catalogue_name.inline for text in titles.values())
    exact = [record for record in runs.batches[0].records if len(record.category.identity.restriction_ids) == 9]
    assert {record.criterion for record in exact} == set(RecordCriterion)
    assert all(record.category.source == "public_lookup" for record in exact)


@pytest.fixture
def public_records() -> MagicMock:
    scope = create_autospec(PublicRecordUnitOfWork, instance=True)
    scope.__aenter__.return_value = scope
    scope.record_queries = create_autospec(RecordQueryRepository, instance=True)
    scope.record_candidates = create_autospec(RecordCandidateRepository, instance=True)
    scope.record_candidates.door_formulas.return_value = {}
    return scope


async def test_public_record_query_preserves_holder_order(public_records: MagicMock) -> None:
    public_records.record_queries.get_title_result.return_value = _result(41, 42)
    public_records.record_queries.list_release_runs.return_value = ()
    public_records.record_queries.list_title_criteria.return_value = ()
    public_records.record_queries.category_tags.return_value = {}, ()
    public_records.record_queries.refresh_pending.return_value = False
    public_records.door_ranges = create_autospec(DoorRangeRegistry, instance=True)
    public_records.door_ranges.list_registered.return_value = ()
    builds = FakePublicBuilds((_public_build(42), _public_build(41)))
    service = PublicRecordQueryService(builds, uow_factory=lambda: public_records)

    detail = await service.get(2222)

    assert detail is not None
    assert [build.id for build in detail.holder_builds] == [41, 42]
    assert builds.requests == [(41, 42)]


async def test_holder_changes_summarize_public_holders_on_both_sides(public_records: MagicMock) -> None:
    public_records.record_queries.list_holder_changes.return_value = (
        RecordHolderChange(
            record_id=2222,
            catalogue_name=catalogue_name("Fastest 2x3 door"),
            criterion=RecordCriterion.FASTEST,
            build_kind=BuildKind.DOOR,
            edition="Java",
            published_at=datetime(2026, 9, 1, tzinfo=UTC),
            holder_build_ids=(42,),
            previous_holder_build_ids=(41, 40),
        ),
    )
    builds = FakePublicBuilds((_public_build(42), _public_build(41)))
    service = PublicRecordQueryService(builds, uow_factory=lambda: public_records)

    (change,) = await service.holder_changes()

    assert [holder.build_id for holder in change.holders] == [42]
    # Build 40 is no longer public, so only its ID remains.
    assert [holder.build_id for holder in change.previous_holders] == [41]
    assert builds.requests == [(42, 41, 40)]


async def test_process_queue_publishes_and_acknowledges_one_kind_per_batch() -> None:
    runs = FakeRuns()
    runs.queued = _full(BuildKind.DOOR, BuildKind.EXTENDER)
    computation = RecordComputationService(
        uow_factory=lambda: RecordScope(FakeCandidates(()), runs),
        actor=WorkerActor(worker_name="test-worker"),
        compute_limiter=anyio.CapacityLimiter(1),
    )

    result = await computation.process_queue()

    assert result.kinds == (BuildKind.DOOR, BuildKind.EXTENDER)
    assert result.rebuild is not None
    assert result.rebuild.run_ids == (1, 2)
    assert runs.completed == (BuildKind.DOOR, BuildKind.EXTENDER)


async def test_width_lookup_filters_tags_and_versions_without_writes() -> None:
    fixed = _door(1, volume=1, opening=10, restrictions=())
    family = replace(
        fixed,
        candidate=replace(fixed.candidate, build_id=2),
        parameterization=DoorParameterization(
            parameters=(
                ExpansionParameter(
                    name="n", minimum=1, maximum_kind="unbounded", initial_steps=(), repeating_steps=(1,)
                ),
            ),
            branches=(ExpansionBranch(opening_width="n", opening_height="2", opening_depth="1", volume="10n"),),
        ),
    )
    wrong_version = replace(family, candidate=replace(family.candidate, build_id=3), version_ids=frozenset({4}))
    wrong_type = replace(family, candidate=replace(family.candidate, build_id=4), types=())
    candidates = FakeCandidates((fixed, family, wrong_version, wrong_type))
    scope = create_autospec(RangePublicationUnitOfWork, instance=True)
    scope.__aenter__.return_value = scope
    scope.record_candidates = candidates
    scope.door_ranges = create_autospec(RangePublicationRepository, instance=True)
    scope.door_ranges.labels.return_value = (RangeLabels(),)
    service = RangePublicationService(
        create_autospec(PermissionService, instance=True),
        uow_factory=lambda: scope,
        analyzer=SubprocessRangeAnalyzer(),
        builds=FakePublicBuilds(()),
        publishing=anyio.CapacityLimiter(1),
        live_lookups=anyio.CapacityLimiter(2),
        actor=AnonymousActor(),
    )
    result = await service.lookup(DoorRangeQuery(height=2, type_ids=frozenset({20}), version_id=3))
    assert result.analysis.status is RegionAnalysisStatus.EXACT
    assert [(r.domain.minimum, r.domain.maximum, r.resolution.holder_ids) for r in result.analysis.regions] == [
        (1, 1, (2,)),
        (2, 2, (1,)),
        (3, None, (2,)),
    ]
    assert {c.build_id for c in result.configurations} == {1, 2}
    scope.commit.assert_not_awaited()


def _expanding_door(*, steps: tuple[int, ...] = (1,), maximum_kind: str = "unbounded") -> CandidateBuild:
    return replace(
        _door(2, volume=1, opening=0, restrictions=()),
        parameterization=DoorParameterization.model_validate(
            {
                "parameters": [
                    {
                        "name": "n",
                        "minimum": 1,
                        "maximum_kind": maximum_kind,
                        "initial_steps": [],
                        "repeating_steps": steps,
                    }
                ],
                "branches": [
                    ExpansionBranch(
                        opening_width="n",
                        opening_height="2",
                        opening_depth="1",
                        volume="5n",
                        timings=(ExpansionTiming(method="opening", expression="n+1", unit="game_tick"),),
                    )
                ],
            }
        ),
    )


async def test_ordinary_records_evaluate_families_and_keep_the_source_evidence() -> None:
    fixed = _door(1, volume=100, opening=10, restrictions=())
    family = _expanding_door()
    candidates = FakeCandidates((fixed, family))
    runs = FakeRuns()
    service = RecordComputationService(
        uow_factory=lambda: RecordScope(candidates, runs),
        actor=AnonymousActor(),
        compute_limiter=anyio.CapacityLimiter(1),
    )
    await service.rebuild(kinds=(BuildKind.DOOR,))
    assert len(runs.batches[0].records) == len(RecordCriterion)
    for record in runs.batches[0].records:
        assert record.door_evidence is not None
        assert record.door_evidence.sources[0].parameterization == family.parameterization
        configuration = next(c for c in record.door_evidence.evaluation.configurations if c.build_id == 2)
        assert configuration.parameters == (("n", 2),)
        assert configuration.volume == 10
        assert configuration.timing_variants == ((3, None, None, None, None, None),)
        assert configuration.completion_at is None
        assert record.resolution.holder_ids == ((1,) if record.criterion is RecordCriterion.FIRST else (2,))
        assert not record.history_complete
        if record.criterion is RecordCriterion.FRONTIER:
            assert [period.holder_ids for period in record.frontier_history] == [(1,)]
            continue
        assert [period.build_ids for period in record.history] == [(1,)]
        assert record.history[0].held_from == fixed.candidate.completion_at


async def test_failed_kind_does_not_roll_back_other_kind_publication() -> None:
    class FailingRuns(FakeRuns):
        @override
        async def publish(self, batch: ComputationBatch) -> RebuildSummary:
            if batch.kind is BuildKind.DOOR:
                raise RuntimeError("door computation failed")
            return await super().publish(batch)

    runs = FailingRuns()
    runs.queued = _full(BuildKind.DOOR, BuildKind.EXTENDER)
    service = RecordComputationService(
        uow_factory=lambda: RecordScope(FakeCandidates(()), runs),
        actor=WorkerActor(worker_name="test-worker"),
        compute_limiter=anyio.CapacityLimiter(1),
    )

    with pytest.raises(RuntimeError, match="door computation failed"):
        await service.process_queue()

    assert runs.completed == (BuildKind.EXTENDER,)
    assert runs.failed == (BuildKind.DOOR, "door computation failed")
    assert [batch.kind for batch in runs.batches] == [BuildKind.EXTENDER]
