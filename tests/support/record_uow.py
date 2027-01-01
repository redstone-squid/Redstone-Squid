"""Record recomputation fixtures. Uncommitted batches and queue changes are discarded."""

from collections.abc import Collection, Iterable, Mapping, Sequence

from squid.core.builds.domain.expansion import ExpansionFormulas
from squid.core.builds.domain.models import BuildKind
from squid.core.builds.domain.openings import Opening
from squid.core.pagination import Page, PageSelector
from squid.core.records.application.candidates import CandidateBuild, CandidateTag
from squid.core.records.application.computation.batch import ComputationBatch, RebuildSummary
from squid.core.records.application.computation.snapshots import LiveGroup
from squid.core.records.application.inspection import RecomputeItem
from squid.core.records.application.ports import RecomputeLease, RecordDiagnosticsRepository, RecordQueryRepository
from squid.core.records.application.read_models import RecordReleaseAlias
from squid.core.records.domain import FormattedTitle, RecordCriterion
from squid.core.records.domain.categories import CategoryIdentity, ScopedCategory
from squid.core.records.domain.models import RecomputeTarget
from tests.support.unit_of_work import PublishingFakeUnitOfWork


class FakeCandidates:
    def __init__(self, candidates: Sequence[CandidateBuild]) -> None:
        self.candidates = tuple(candidates)

    async def bedrock_version_ids(self) -> frozenset[int]:
        return frozenset()

    async def begin_computation(self) -> None:
        pass

    async def list_confirmed(self, kind: BuildKind) -> Sequence[CandidateBuild]:
        return tuple(candidate for candidate in self.candidates if candidate.kind is kind)

    async def get(self, build_id: int) -> CandidateBuild | None:
        return next((c for c in self.candidates if c.candidate.build_id == build_id), None)

    async def list_for_door_openings(
        self,
        openings: Collection[Opening],
        orientations: Collection[str],
        *,
        edition: str,
        pattern_slugs: Collection[str] = (),
    ) -> Sequence[CandidateBuild]:
        raise NotImplementedError

    async def door_formulas(self, build_ids: Collection[int]) -> Mapping[int, ExpansionFormulas]:
        raise NotImplementedError

    async def tags(self, slugs: Collection[str]) -> Mapping[str, CandidateTag]:
        raise NotImplementedError

    async def trapdoor(self) -> CandidateTag | None:
        raise NotImplementedError

    async def list_for_door_opening(
        self, opening: Opening, orientation: str, version_id: int | None = None, *, edition: str = "Java"
    ) -> Sequence[CandidateBuild]:
        return tuple(
            candidate
            for candidate in self.candidates
            if candidate.door is not None
            and candidate.door.orientation == orientation
            and (version_id is None or version_id in candidate.version_ids)
            and (candidate.formulas is not None or candidate.door_opening == opening)
        )


class FakeRuns:
    """Capture publication and queue changes in the same transaction.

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
        self.queued: tuple[RecomputeLease, ...] = ()
        self.completed: tuple[BuildKind, ...] = ()
        self.failed: tuple[BuildKind | None, str] | None = None

    async def activate_rules(self) -> None:
        pass

    async def active_rules_revision_id(self, kind: BuildKind) -> int:
        return 7

    async def catalogue_releases(self, kind: BuildKind) -> dict[int, str]:
        return {}

    async def set_version_alias(self, edition: str, name: str, version_id: int) -> RecordReleaseAlias:
        raise NotImplementedError

    async def active_current_version_id(self, edition: str = "Java") -> int | None:
        return None

    async def refresh_current_version(self) -> None:
        pass

    async def input_generation(self, kind: BuildKind) -> int:
        return 1

    async def live_groups(self, kind: BuildKind) -> tuple[LiveGroup, ...]:
        return ()

    async def live_categories(
        self, kind: BuildKind, groups: Iterable[LiveGroup] | None = None
    ) -> frozenset[ScopedCategory]:
        return frozenset()

    async def memberships(self, kind: BuildKind, build_ids: frozenset[int]) -> dict[int, frozenset[ScopedCategory]]:
        return {}

    async def pending_builds(self, kind: BuildKind) -> frozenset[int]:
        return frozenset()

    async def record_categories(self, record_ids: frozenset[int]) -> frozenset[ScopedCategory]:
        return frozenset(self.categories_by_record[i] for i in record_ids if i in self.categories_by_record)

    async def publish(self, batch: ComputationBatch) -> RebuildSummary:
        self.batches.append(batch)
        return RebuildSummary(run_ids=(len(self.batches),), records=len(batch.records))

    async def list_requested_categories(self, kind: BuildKind) -> Sequence[CategoryIdentity]:
        return tuple(self.requested.get(kind, ()))

    async def save_requested_category(
        self,
        rules_revision_id: int,
        category: CategoryIdentity,
        titles: Mapping[RecordCriterion, FormattedTitle],
    ) -> Mapping[RecordCriterion, int]:
        assert rules_revision_id == 7
        self.requested.setdefault(category.kind, []).append(category)
        self.requested_titles[category] = dict(titles)
        return {criterion: id_ for id_, criterion in enumerate(titles, 1)}

    async def request_record(self, record_id: int) -> bool:
        self.record_requests.append(record_id)
        return True

    async def request_full(self, kinds: Sequence[BuildKind], *, target: RecomputeTarget) -> None:
        self.queued += tuple(
            RecomputeLease(kind=kind, full=True, audit=target is RecomputeTarget.AUDIT) for kind in kinds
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


class RecordScope(PublishingFakeUnitOfWork[FakeRuns]):
    def __init__(self, candidates: FakeCandidates, runs: FakeRuns) -> None:
        super().__init__(runs)
        self.record_candidates = candidates
        self.record_settings = self.state
        self.record_publication = self.state
        self.record_queue = self.state

    @property
    def record_queries(self) -> RecordQueryRepository:
        raise AssertionError("Recomputation must not read published records")

    @property
    def record_diagnostics(self) -> RecordDiagnosticsRepository:
        raise AssertionError("Recomputation must not read staff diagnostics")
