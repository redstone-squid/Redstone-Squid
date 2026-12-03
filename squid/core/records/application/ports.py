"""Ports used by record application services."""

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from squid.core.actors import ActingContext
from squid.core.builds.application.queries import PublicBuildMention, PublicBuildSummary
from squid.core.builds.domain import DoorOpeningFilter
from squid.core.catalogue.domain.titles import CatalogueName
from squid.core.pagination import Page, PageSelector
from squid.core.records.application.doors.range_analysis import DoorRangeAnalysis, DoorRangeQuery
from squid.core.records.application.doors.region_publications import DoorRegionReader
from squid.core.records.application.models import (
    CandidateBuild,
    ComputationBatch,
    GroupedRecordResult,
    PriorPublication,
    PublishedRecordResult,
    RebuildSummary,
    RecomputeItem,
    RecomputeTarget,
    RecordCategoryChoices,
    RecordCategorySort,
    RecordDrift,
    RecordEditionReleases,
    RecordGap,
    RecordHolderChange,
    RecordHolderPeriod,
    RecordLedgerState,
    RecordListFilters,
    RecordListSort,
    RecordNameDiagnostic,
    RecordReleaseAlias,
    RecordReleaseCoverage,
    RecordSibling,
    ReleaseStanding,
    ScopedCategory,
)
from squid.core.records.domain import BuildKind, CandidateGap, FormattedTitle, RecordCriterion
from squid.core.records.domain.categories import CategoryIdentity
from squid.core.records.domain.frontier import FrontierResolution
from squid.core.unit_of_work import UnitOfWork
from squid.core.versions.domain import Edition


@dataclass(frozen=True, slots=True)
class RecomputeLease:
    """Queued items of one kind, claimed together and acknowledged by their tokens.

    A full lease recomputes every category; `backstop` also reports drift.
    `builds` and `records` are the changed builds and requested records; a full
    lease still carries them so the backstop can tell expected changes apart.
    An empty lease has no kind.
    """

    kind: BuildKind | None
    claim_tokens: tuple[uuid.UUID, ...] = ()
    full: bool = False
    backstop: bool = False
    builds: frozenset[int] = frozenset()
    records: frozenset[int] = frozenset()


@dataclass(frozen=True, slots=True)
class StoredRecord:
    """A record's identity and what is published for it, for inspection."""

    record_id: int
    catalogue_name: CatalogueName | None
    kind: BuildKind
    criterion: RecordCriterion
    version_id: int | None
    category_key: str
    holder_build_ids: tuple[int, ...]
    gaps: tuple[CandidateGap, ...]
    member_build_ids: tuple[int, ...]
    frontier: FrontierResolution | None = None


class RecordCandidateRepository(Protocol):
    """Load approved builds eligible to become computation candidates."""

    async def begin_computation(self) -> None:
        """Pin a consistent read/write snapshot; call first in a fresh unit of work."""
        ...

    async def bedrock_version_ids(self) -> frozenset[int]: ...

    async def list_confirmed(self, kind: BuildKind) -> Sequence[CandidateBuild]: ...

    async def list_for_door_widths(
        self,
        height: int,
        depth: int,
        orientation: str,
        version_id: int | None,
        *,
        edition: Edition = "Java",
        minimum: int,
        maximum: int | None,
    ) -> Sequence[CandidateBuild]:
        """Read a consistent width population; call first in a fresh unit of work.

        Fixed doors retain their opening dimensions. Families have no fixed
        opening and still require domain analysis before competing.
        """
        ...


class DoorRangeAnalyzer(Protocol):
    """Run admitted arithmetic outside the caller's database transaction."""

    async def analyze(self, sources: Sequence[CandidateBuild], query: DoorRangeQuery) -> DoorRangeAnalysis: ...


class PublicBuildSummaryReader(Protocol):
    """Load only build fields approved for public record details."""

    async def get_public_summaries(
        self, build_ids: Sequence[int], *, context: ActingContext
    ) -> Sequence[PublicBuildSummary]: ...


class RecordBuildReader(PublicBuildSummaryReader, Protocol):
    async def get_public_mentions(
        self, build_ids: Sequence[int], *, context: ActingContext
    ) -> Sequence[PublicBuildMention]: ...


class RecordRunRepository(Protocol):
    """Persist current record results and the queue of work that recomputes them."""

    async def active_rules_revision_id(self) -> int: ...

    async def catalogue_releases(self, kind: BuildKind) -> dict[int, str]: ...

    async def list_releases(self) -> tuple[RecordEditionReleases, ...]: ...

    async def set_version_alias(self, edition: Edition, name: str, version_id: int) -> RecordReleaseAlias: ...

    async def version_alias_id(self, edition: Edition, name: str) -> int | None: ...

    async def active_current_version_id(self, edition: Edition = "Java") -> int | None: ...

    async def refresh_current_version(self) -> None: ...

    async def input_generation(self, kind: BuildKind) -> int: ...

    async def prior_publication(self, kind: BuildKind, build_ids: frozenset[int]) -> PriorPublication: ...

    async def release_outcome_at(
        self,
        *,
        kind: BuildKind,
        category_key: str,
        criterion: RecordCriterion,
        version_id: int,
        at: datetime | None = None,
    ) -> dict[str, object] | None:
        """Look up a release result at a completion date, or its current standing when omitted."""
        ...

    async def get_release_standing(
        self, *, title_id: int, version_id: int, at: datetime | None = None, as_published_at: datetime | None = None
    ) -> ReleaseStanding | None: ...

    async def list_release_standings(
        self,
        *,
        version_id: int,
        kind: BuildKind | None,
        criterion: RecordCriterion | None,
        selector: PageSelector,
        page_size: int,
        opening: DoorOpeningFilter,
    ) -> Page[ReleaseStanding]: ...

    async def pending_builds(self, kind: BuildKind) -> frozenset[int]:
        """Return every build with queued work for `kind`, claimed or not."""
        ...

    async def record_categories(self, record_ids: frozenset[int]) -> frozenset[ScopedCategory]: ...

    async def publish(self, batch: ComputationBatch) -> RebuildSummary: ...

    async def list_gaps(self, *, kind: BuildKind | None = None) -> Sequence[RecordGap]: ...

    async def list_title_gaps(self, *, kind: BuildKind | None = None) -> Sequence[RecordNameDiagnostic]: ...

    async def get_published_record(self, result_id: int) -> PublishedRecordResult | None: ...

    async def get_latest_record(self, record_id: int) -> PublishedRecordResult | None:
        """Return the current result, or a retired record's last name without holders."""
        ...

    async def get_record_history(self, record_id: int) -> tuple[RecordHolderPeriod, ...]: ...

    async def list_ledger(self, record_id: int) -> tuple[RecordLedgerState, ...]: ...

    async def get_ledger_state_at(self, record_id: int, at: datetime) -> RecordLedgerState | None: ...

    async def list_siblings(self, record_id: int) -> tuple[RecordSibling, ...]: ...

    async def get_release_coverage(self, record_id: int) -> RecordReleaseCoverage | None: ...

    async def stored_record(self, record_id: int) -> StoredRecord | None: ...

    async def list_published_records(
        self, *, selector: PageSelector, sort: RecordListSort, filters: RecordListFilters, page_size: int
    ) -> Page[PublishedRecordResult]: ...

    async def count_published_records(self, *, filters: RecordListFilters) -> int: ...

    async def list_record_categories(
        self, *, selector: PageSelector, sort: RecordCategorySort, filters: RecordListFilters, page_size: int
    ) -> Page[tuple[PublishedRecordResult, ...]]: ...

    async def list_record_series(
        self, *, selector: PageSelector, sort: RecordCategorySort, filters: RecordListFilters, page_size: int
    ) -> Page[tuple[str, tuple[GroupedRecordResult, ...]]]: ...

    async def record_category_choices(
        self, *, filters: RecordListFilters, use_cache: bool = False
    ) -> RecordCategoryChoices: ...

    async def list_holder_changes(self, *, filters: RecordListFilters, limit: int) -> tuple[RecordHolderChange, ...]:
        """Return the latest holder changes of live records, newest first."""
        ...

    async def list_requested_categories(self, kind: BuildKind) -> Sequence[CategoryIdentity]: ...

    async def save_requested_category(
        self,
        rules_revision_id: int,
        category: CategoryIdentity,
        titles: Mapping[RecordCriterion, FormattedTitle],
    ) -> int:
        """Save a category in every maintained scope and queue its records; return how many."""
        ...

    async def request_record_recompute(self, record_id: int) -> bool: ...

    async def request_full_recompute(self, kinds: Sequence[BuildKind], *, target: RecomputeTarget) -> None: ...

    async def claim_recompute(self, *, limit: int) -> RecomputeLease: ...

    async def complete_recompute(self, lease: RecomputeLease) -> None: ...

    async def fail_recompute(self, lease: RecomputeLease, error: str) -> None: ...

    async def list_recompute_queue(self, *, selector: PageSelector, page_size: int) -> Page[RecomputeItem]: ...

    async def list_drift(self, *, selector: PageSelector, page_size: int) -> Page[RecordDrift]: ...


class RecordQueryUnitOfWork(UnitOfWork, Protocol):
    @property
    def records(self) -> RecordRunRepository: ...


class DoorRangeRegistry(Protocol):
    async def list_registered(self) -> Sequence[tuple[int, DoorRangeQuery]]:
        """Return every registered door range query with its ID, oldest first."""
        ...


class PublicRecordUnitOfWork(RecordQueryUnitOfWork, Protocol):
    @property
    def record_ranges(self) -> DoorRangeRegistry: ...

    @property
    def record_regions(self) -> DoorRegionReader: ...


class RecordUnitOfWork(RecordQueryUnitOfWork, Protocol):
    @property
    def record_candidates(self) -> RecordCandidateRepository: ...
