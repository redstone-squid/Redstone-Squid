from collections.abc import Collection, Mapping, Sequence
from dataclasses import replace
from datetime import UTC, datetime
from functools import partial
from typing import cast, override
from unittest.mock import create_autospec

import anyio
import pytest

from squid.core.actors import AnonymousActor, WorkerActor
from squid.core.builds.application.queries import (
    BuildRecordSummary,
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
from squid.core.door_ranges.application.analysis import DoorRangeQuery, RangeLabels
from squid.core.door_ranges.application.ports import (
    DoorRangeAnalyzer,
    RangePublicationRepository,
    RangePublicationUnitOfWork,
)
from squid.core.door_ranges.application.publication import RangePublicationService
from squid.core.door_ranges.infrastructure.analyzer import SubprocessRangeAnalyzer
from squid.core.pagination import FIRST_PAGE, Page, PageSelector, offset_page
from squid.core.permissions.application.services import PermissionService
from squid.core.records.application import (
    PublicRecordQueryService,
    RecordComputationService,
    RecordService,
)
from squid.core.records.application.candidates import CandidateBuild, CandidateTag
from squid.core.records.application.computation.batch import ComputationBatch, RebuildSummary
from squid.core.records.application.computation.snapshots import PriorPublication, RecordSnapshot
from squid.core.records.application.inspection import RecomputeItem, RecordDrift, RecordGap, RecordNameDiagnostic
from squid.core.records.application.ports import RecomputeLease, StoredRecord
from squid.core.records.application.read_models import (
    ALL_RECORDS,
    GroupedStanding,
    RecordCategoryChoices,
    RecordCategorySort,
    RecordCriterionTab,
    RecordEditionReleases,
    RecordHolderChange,
    RecordListFilters,
    RecordListSort,
    RecordReleaseAlias,
    ReleaseRun,
)
from squid.core.records.application.standings import StandingHolder, StandingOutcome, TitleStanding
from squid.core.records.domain import (
    BuildKind,
    Candidate,
    DoorCategory,
    FormattedTitle,
    RecordCriterion,
    RecordVersionShortcut,
    TimingVariant,
)
from squid.core.records.domain.build_records import BuildRecords
from squid.core.records.domain.categories import CategoryIdentity, DoorShape, ScopedCategory
from squid.core.records.domain.models import RecomputeTarget, RecordRelease, RecordTagRole
from squid.core.records.domain.regions.widths import RegionAnalysisStatus
from tests.support.catalogue import catalogue_name
from tests.support.database import TEST_WORKER
from tests.support.record_uow import FakeCandidates, RecordQueryScope, RecordScope, RecordStore


class FakeRuns:
    """Capture published batches and supply the configured record queries.

    RecordScope copies this state and publishes it on commit, so a failed
    publication leaves batches unchanged. `queued` holds leases to hand out;
    queue methods record calls without enforcing claim-token ownership.
    """

    def __init__(self) -> None:
        self.batches: list[ComputationBatch] = []
        self.requested: dict[BuildKind, list[CategoryIdentity]] = {}
        self.categories_by_record: dict[int, ScopedCategory] = {}
        self.requested_titles: dict[CategoryIdentity, dict[RecordCriterion, FormattedTitle]] = {}
        self.record_requests: list[int] = []
        self.gap_rows: tuple[RecordGap, ...] = ()
        self.holder_changes: tuple[RecordHolderChange, ...] = ()
        self.pending = False
        self.title_gap_rows: tuple[RecordNameDiagnostic, ...] = ()
        self.queued: tuple[RecomputeLease, ...] = ()
        self.completed: tuple[BuildKind, ...] = ()
        self.failed: tuple[BuildKind | None, str] | None = None
        self.current_version_id: int | None = None
        self.listed: list[TitleStanding] = []
        self.standings: dict[tuple[int, str], TitleStanding] = {}
        self.publication = 1

    async def active_rules_revision_id(self) -> int:
        return 7

    async def get_title_standing(
        self, title_id: int, version: str, *, at: datetime | None = None, as_published_at: datetime | None = None
    ) -> TitleStanding | None:
        return self.standings.get((title_id, version))

    async def list_release_runs(self, title_id: int) -> tuple[ReleaseRun, ...]:
        return ()

    async def list_title_criteria(self, title_id: int) -> tuple[RecordCriterionTab, ...]:
        return ()

    async def tag_slugs(self, tag_ids: Collection[int]) -> Mapping[int, str]:
        return {}

    async def refresh_pending(self, kind: BuildKind) -> bool:
        return self.pending

    async def catalogue_releases(self, kind: BuildKind) -> dict[int, str]:
        return {} if self.current_version_id is None else {self.current_version_id: "Java 1.21.7"}

    async def list_releases(self) -> tuple[RecordEditionReleases, ...]:
        return ()

    async def set_version_alias(self, edition: str, name: str, version_id: int) -> RecordReleaseAlias:
        raise NotImplementedError

    async def version_alias_id(self, edition: str, name: str) -> int | None:
        return await self.active_current_version_id(edition) if name == "up_to_date" else None

    async def active_current_version_id(self, edition: str = "Java") -> int | None:
        return self.current_version_id if edition == "Java" else None

    async def refresh_current_version(self) -> None:
        pass

    async def input_generation(self, kind: BuildKind) -> int:
        return 1

    async def prior_publication(self, kind: BuildKind, build_ids: frozenset[int]) -> PriorPublication:
        return PriorPublication()

    async def pending_builds(self, kind: BuildKind) -> frozenset[int]:
        return frozenset()

    async def record_categories(self, record_ids: frozenset[int]) -> frozenset[ScopedCategory]:
        return frozenset(self.categories_by_record[i] for i in record_ids if i in self.categories_by_record)

    async def publish(self, batch: ComputationBatch) -> RebuildSummary:
        self.batches.append(batch)
        return RebuildSummary(run_ids=(len(self.batches),), records=len(batch.records))

    async def list_gaps(self, *, kind: BuildKind | None = None) -> Sequence[RecordGap]:
        return self.gap_rows

    async def list_title_gaps(self, *, kind: BuildKind | None = None) -> Sequence[RecordNameDiagnostic]:
        return self.title_gap_rows

    async def stored_record(self, title_id: int, version: str = "all_time") -> StoredRecord | None:
        return None

    def _in_scope(self, filters: RecordListFilters) -> list[TitleStanding]:
        return [
            standing
            for standing in self.listed
            if (standing.version_id is None) == (filters.version_scope is RecordVersionShortcut.ALL_TIME)
        ]

    async def build_titles(self, build_ids: Collection[int]) -> dict[int, BuildRecords]:
        return {}

    async def build_title_counts(self, build_ids: Collection[int]) -> dict[int, BuildRecordSummary]:
        return {}

    async def pattern_holders(self, tag_ids: Sequence[int]) -> dict[int, list[int]]:
        holders = {
            tag: {
                build_id
                for standing in self.listed
                if standing.version_id is None and tag in standing.category.shape.type_ids
                for build_id in standing.holder_build_ids
            }
            for tag in tag_ids
        }
        return {tag: sorted(ids, reverse=True) for tag, ids in holders.items()}

    async def catalogue_offset(self, title_id: int, *, filters: RecordListFilters) -> int | None:
        return next((i for i, row in enumerate(self._in_scope(filters)) if row.title_id == title_id), None)

    async def list_published_records(
        self,
        *,
        selector: PageSelector = FIRST_PAGE,
        sort: RecordListSort = RecordListSort.ID,
        filters: RecordListFilters = ALL_RECORDS,
        page_size: int,
    ) -> Page[TitleStanding]:
        return offset_page(self._in_scope(filters), offset=selector.offset, page_size=page_size)

    async def count_published_records(self, *, filters: RecordListFilters = ALL_RECORDS) -> int:
        return len(self._in_scope(filters))

    async def list_record_categories(
        self,
        *,
        selector: PageSelector = FIRST_PAGE,
        sort: RecordCategorySort = RecordCategorySort.CATALOGUE,
        filters: RecordListFilters = ALL_RECORDS,
        page_size: int,
    ) -> Page[tuple[GroupedStanding, ...]]:
        categories: dict[CategoryIdentity, list[GroupedStanding]] = {}
        for standing in self._in_scope(filters):
            name = standing.name.without_criterion(standing.criterion)
            categories.setdefault(standing.category, []).append(GroupedStanding(standing, name, name))
        return offset_page(
            [tuple(categories[key]) for key in sorted(categories)], offset=selector.offset, page_size=page_size
        )

    async def list_record_series(
        self,
        *,
        selector: PageSelector = FIRST_PAGE,
        sort: RecordCategorySort = RecordCategorySort.CATALOGUE,
        filters: RecordListFilters = ALL_RECORDS,
        page_size: int,
    ) -> Page[tuple[int, tuple[GroupedStanding, ...]]]:
        return offset_page((), offset=selector.offset, page_size=page_size)

    async def record_category_choices(self, *, filters: RecordListFilters = ALL_RECORDS) -> RecordCategoryChoices:
        return RecordCategoryChoices((), (), (), (), (), (), (), ())

    async def record_criteria(self, *, filters: RecordListFilters = ALL_RECORDS) -> tuple[RecordCriterion, ...]:
        return tuple(dict.fromkeys(standing.criterion for standing in self.listed))

    async def publication_marker(self) -> int:
        return self.publication

    async def list_holder_changes(
        self, *, filters: RecordListFilters = ALL_RECORDS, limit: int
    ) -> tuple[RecordHolderChange, ...]:
        return self.holder_changes[:limit]

    async def list_requested_categories(self, kind: BuildKind) -> Sequence[CategoryIdentity]:
        return tuple(self.requested.get(kind, ()))

    async def save_requested_category(
        self,
        rules_revision_id: int,
        category: CategoryIdentity,
        titles: Mapping[RecordCriterion, FormattedTitle],
    ) -> int:
        assert rules_revision_id == 7
        self.requested.setdefault(category.kind, []).append(category)
        self.requested_titles[category] = dict(titles)
        return len(titles)

    async def request_record(self, record_id: int) -> bool:
        self.record_requests.append(record_id)
        return True

    async def request_full(self, kinds: Sequence[BuildKind], *, target: RecomputeTarget) -> None:
        self.queued += tuple(
            RecomputeLease(kind=kind, full=True, backstop=target is RecomputeTarget.BACKSTOP) for kind in kinds
        )

    async def claim(self, *, limit: int) -> RecomputeLease:
        if not self.queued:
            return RecomputeLease(kind=None)
        lease, *rest = self.queued
        self.queued = tuple(rest)
        return lease

    async def complete(self, lease: RecomputeLease) -> None:
        assert lease.kind is not None
        self.completed += (lease.kind,)

    async def fail(self, lease: RecomputeLease, error: str) -> None:
        self.failed = (lease.kind, error)

    async def list_items(self, *, selector: PageSelector, page_size: int) -> Page[RecomputeItem]:
        return Page((), 0, None, None)

    async def list_drift(self, *, selector: PageSelector = FIRST_PAGE, page_size: int) -> Page[RecordDrift]:
        return offset_page((), offset=selector.offset, page_size=page_size)


def _full(*kinds: BuildKind) -> tuple[RecomputeLease, ...]:
    return tuple(RecomputeLease(kind=kind, full=True) for kind in kinds)


class FakePublicBuilds:
    def __init__(self, summaries: Sequence[PublicBuildSummary]) -> None:
        self.summaries = {summary.id: summary for summary in summaries}
        self.requests: list[tuple[int, ...]] = []

    async def get_public_mentions(self, build_ids: Sequence[int]) -> Sequence[PublicBuildMention]:
        return tuple(PublicBuildMention.from_summary(build) for build in await self.get_public_summaries(build_ids))

    async def get_public_summaries(
        self, build_ids: Sequence[int], *, include_record_counts: bool = True
    ) -> Sequence[PublicBuildSummary]:
        self.requests.append(tuple(build_ids))
        return tuple(self.summaries[build_id] for build_id in build_ids if build_id in self.summaries)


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
        version_spec=None,
        versions=(),
        version_ranges=(),
        opening_time=None,
        closing_time=None,
        created_at=None,
        updated_at=None,
    )


def _standing(*holder_build_ids: int, version_id: int | None = None) -> TitleStanding:
    return TitleStanding(
        2222,
        version_id,
        1,
        CategoryIdentity(DoorShape("2x3", "Door")),
        RecordCriterion.FASTEST,
        StandingOutcome(tuple(StandingHolder(id_, {}) for id_ in holder_build_ids)),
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


async def test_build_standings_follow_the_holder_for_each_release() -> None:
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
        for _, r in await service.standings(snapshot, challenger, {4: release})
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


@pytest.mark.asyncio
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


@pytest.mark.asyncio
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

    assert queued == len(RecordCriterion)
    identity = runs.requested[BuildKind.DOOR][0]
    assert identity.restriction_ids == tuple(range(1, 10))
    titles = runs.requested_titles[identity]
    assert set(titles) == set(RecordCriterion)
    assert all("2x2" in text.catalogue_name.inline for text in titles.values())
    assert all("r[" not in text.catalogue_name.inline for text in titles.values())
    exact = [record for record in runs.batches[0].records if len(record.category.identity.restriction_ids) == 9]
    assert {record.criterion for record in exact} == set(RecordCriterion)
    assert all(record.category.source == "public_lookup" for record in exact)


@pytest.mark.asyncio
async def test_public_record_query_preserves_holder_order() -> None:
    runs = FakeRuns()
    runs.standings[2222, "all_time"] = _standing(41, 42)
    builds = FakePublicBuilds((_public_build(42), _public_build(41)))
    service = PublicRecordQueryService(builds, uow_factory=lambda: RecordQueryScope(runs))

    detail = await service.get(2222)

    assert detail is not None
    assert [build.id for build in detail.holder_builds] == [41, 42]
    assert builds.requests == [(41, 42)]


@pytest.mark.asyncio
async def test_holder_changes_summarize_public_holders_on_both_sides() -> None:
    runs = FakeRuns()
    runs.holder_changes = (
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
    service = PublicRecordQueryService(builds, uow_factory=lambda: RecordQueryScope(runs))

    (change,) = await service.holder_changes()

    assert [holder.build_id for holder in change.holders] == [42]
    # Build 40 is no longer public, so only its ID remains.
    assert [holder.build_id for holder in change.previous_holders] == [41]
    assert builds.requests == [(42, 41, 40)]


@pytest.mark.asyncio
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


class RangeScope(RecordScope):
    def __init__(self, candidates: FakeCandidates, runs: RecordStore) -> None:
        super().__init__(candidates, runs)
        ranges = create_autospec(RangePublicationRepository, instance=True)
        ranges.labels.return_value = (RangeLabels(),)
        self.door_ranges = ranges


def _range_service(
    candidates: FakeCandidates, runs: FakeRuns, analyzer: DoorRangeAnalyzer, *, live_concurrency: int = 2
) -> partial[RangePublicationService]:
    def scope() -> RangePublicationUnitOfWork:
        return cast(RangePublicationUnitOfWork, RangeScope(candidates, runs))

    return partial(
        RangePublicationService,
        create_autospec(PermissionService, instance=True),
        uow_factory=scope,
        analyzer=analyzer,
        builds=FakePublicBuilds(()),
        # Opened services share the process's limiters, as the runtime's do.
        publishing=anyio.CapacityLimiter(1),
        live_lookups=anyio.CapacityLimiter(live_concurrency),
    )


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
    runs = FakeRuns()
    service = _range_service(candidates, runs, SubprocessRangeAnalyzer())
    result = await service(actor=AnonymousActor()).lookup(
        DoorRangeQuery(height=2, type_ids=frozenset({20}), version_id=3)
    )
    assert result.analysis.status is RegionAnalysisStatus.EXACT
    assert [(r.domain.minimum, r.domain.maximum, r.resolution.holder_ids) for r in result.analysis.regions] == [
        (1, 1, (2,)),
        (2, 2, (1,)),
        (3, None, (2,)),
    ]
    assert {c.build_id for c in result.configurations} == {1, 2}
    assert runs.batches == []
    assert runs.requested == {}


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
