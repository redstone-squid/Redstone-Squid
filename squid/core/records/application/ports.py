"""Ports used by record application services."""

import uuid
from collections.abc import Collection, Hashable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from squid.core.builds.application.queries import (
    BuildListFilters,
    MeasuredBuilds,
    PublicBuildMention,
    PublicBuildSummary,
)
from squid.core.builds.domain.expansion import DoorParameterization
from squid.core.builds.domain.openings import Opening
from squid.core.catalogue.domain.titles import CatalogueName
from squid.core.pagination import Page, PageSelector
from squid.core.records.application.candidates import CandidateBuild, CandidateTag
from squid.core.records.application.computation.batch import ComputationBatch, RebuildSummary
from squid.core.records.application.computation.snapshots import PriorPublication
from squid.core.records.application.doors.region_publications import DoorRegionReader
from squid.core.records.application.doors.span_records import SpanRecordReader, WonSpans
from squid.core.records.application.inspection import RecomputeItem, RecordDrift, RecordGap, RecordNameDiagnostic
from squid.core.records.application.read_models import (
    ListedResult,
    RecordCategoryChoices,
    RecordCriterionTab,
    RecordEditionReleases,
    RecordGrouping,
    RecordHolderChange,
    RecordListFilters,
    RecordListSort,
    RecordPage,
    RecordReleaseAlias,
    RecordVariants,
    ReleaseRun,
    SavedRecord,
)
from squid.core.records.application.results import TitleResult
from squid.core.records.domain import BuildKind, CandidateGap, FormattedTitle, RecordCriterion
from squid.core.records.domain.build_records import BuildRecords
from squid.core.records.domain.categories import CategoryIdentity, ScopedCategory
from squid.core.records.domain.frontier import FrontierResolution
from squid.core.records.domain.models import RecomputeTarget
from squid.core.tags.domain.models import TagLink
from squid.core.unit_of_work import ReadUnitOfWork, UnitOfWork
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
    category: CategoryIdentity
    holder_build_ids: tuple[int, ...]
    gaps: tuple[CandidateGap, ...]
    member_build_ids: tuple[int, ...]
    frontier: FrontierResolution | None = None


class DoorCandidateReader(Protocol):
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


class RecordCandidateRepository(DoorCandidateReader, Protocol):
    """Load approved builds eligible to become computation candidates."""

    async def begin_computation(self) -> None:
        """Pin a consistent read/write snapshot; call first in a fresh unit of work."""
        ...

    async def list_for_door_openings(
        self, openings: Collection[Opening], orientations: Collection[str], *, edition: Edition
    ) -> Sequence[CandidateBuild]:
        """`list_for_door_widths` for separate openings, in every version of an edition."""
        ...

    async def tags(self, slugs: Collection[str]) -> Mapping[str, CandidateTag]:
        """Official patterns and restrictions by current or former slug. Unknown slugs are left out."""
        ...

    async def trapdoor(self) -> CandidateTag | None:
        """The restriction that makes a door a trapdoor."""
        ...

    async def door_formulas(self, build_ids: Collection[int]) -> Mapping[int, DoorParameterization]:
        """The formulas of the expandable doors among `build_ids` that have any."""
        ...

    async def bedrock_version_ids(self) -> frozenset[int]: ...

    async def list_confirmed(self, kind: BuildKind) -> Sequence[CandidateBuild]: ...

    async def get(self, build_id: int) -> CandidateBuild | None:
        """The build as a candidate, or None unless it is a door or extender that competes."""
        ...


class PublicBuildSummaryReader(Protocol):
    """Load only build fields approved for public record details."""

    async def get_public_summaries(
        self, build_ids: Sequence[int], *, include_holding: bool = True
    ) -> Sequence[PublicBuildSummary]: ...


class RecordBuildReader(PublicBuildSummaryReader, Protocol):
    async def get_public_mentions(self, build_ids: Sequence[int]) -> Sequence[PublicBuildMention]: ...

    async def measured(self, filters: BuildListFilters) -> MeasuredBuilds: ...


class RecordVersionReader(Protocol):
    async def active_current_version_id(self, edition: Edition = "Java") -> int | None: ...


class RecordSettingsRepository(RecordVersionReader, Protocol):
    """The active rules revision and release aliases."""

    async def active_rules_revision_id(self) -> int: ...

    async def set_version_alias(self, edition: Edition, name: str, version_id: int) -> RecordReleaseAlias: ...

    async def refresh_current_version(self) -> None: ...


class RecordQueue(Protocol):
    """Queued recompute requests, claimed one build kind at a time."""

    async def request_record(self, record_id: int) -> bool: ...

    async def request_full(self, kinds: Sequence[BuildKind], *, target: RecomputeTarget) -> None: ...

    async def claim(self, *, limit: int) -> RecomputeLease: ...

    async def complete(self, lease: RecomputeLease) -> None: ...

    async def fail(self, lease: RecomputeLease, error: str) -> None: ...

    async def pending_builds(self, kind: BuildKind) -> frozenset[int]:
        """Return every build with queued work for `kind`, claimed or not."""
        ...

    async def list_items(self, *, selector: PageSelector, page_size: int) -> Page[RecomputeItem]: ...


class RecordPublicationRepository(Protocol):
    """Stage a computed batch's publication in the caller's transaction."""

    async def catalogue_releases(self, kind: BuildKind) -> dict[int, str]: ...

    async def input_generation(self, kind: BuildKind) -> int: ...

    async def prior_publication(self, kind: BuildKind, build_ids: frozenset[int]) -> PriorPublication: ...

    async def record_categories(self, record_ids: frozenset[int]) -> frozenset[ScopedCategory]: ...

    async def publish(self, batch: ComputationBatch) -> RebuildSummary: ...

    async def list_requested_categories(self, kind: BuildKind) -> Sequence[CategoryIdentity]: ...

    async def save_requested_category(
        self,
        rules_revision_id: int,
        category: CategoryIdentity,
        titles: Mapping[RecordCriterion, FormattedTitle],
    ) -> Mapping[RecordCriterion, int]:
        """Save a category in every maintained scope and queue its records; return their IDs."""
        ...


class RecordQueryRepository(Protocol):
    """Public reads of published results."""

    async def list_releases(self) -> tuple[RecordEditionReleases, ...]: ...

    async def get_title_result(
        self, title_id: int, version: str, *, at: datetime | None = None, as_published_at: datetime | None = None
    ) -> TitleResult | None:
        """Return a title's result in a scope key: `all_time`, a version ID or an alias name."""
        ...

    async def list_release_runs(self, title_id: int) -> tuple[ReleaseRun, ...]: ...

    async def list_title_criteria(self, title_id: int) -> tuple[RecordCriterionTab, ...]: ...

    async def list_variants(self, title_id: int, version: str) -> RecordVariants | None:
        """Return the records one change away in a scope key, or None for an unknown title."""
        ...

    async def scope(self, filters: RecordListFilters) -> frozenset[int] | None:
        """The releases a listing's version names, or None for all-time."""
        ...

    async def saved_records(
        self, categories: Collection[CategoryIdentity], criterion: RecordCriterion, scope: frozenset[int] | None
    ) -> Mapping[CategoryIdentity, SavedRecord]:
        """Find the saved record of each door category. Categories without one are left out."""
        ...

    async def category_tags(self, tag_ids: Collection[int]) -> tuple[Mapping[int, str], tuple[TagLink, ...]]:
        """Current filter slugs and public links in category order."""
        ...

    async def trapdoor_id(self) -> int | None:
        """The ID of the restriction that makes a door a trapdoor."""
        ...

    async def refresh_pending(self, kind: BuildKind) -> bool:
        """Whether the kind has queued work that could still change its records."""
        ...

    async def build_titles(
        self, build_ids: Collection[int], *, headlines_only: bool = False, won: Mapping[int, WonSpans] | None = None
    ) -> Mapping[int, BuildRecords]:
        """Return the titles each approved build holds, ties or held; builds with none are left out.

        `headlines_only` leaves out titles that a broader one the build holds or held implies, and ties.
        With `won`, by build, it also leaves out records at the sizes those ranges cover.
        """
        ...

    async def record_holders(self, build_ids: Collection[int]) -> Collection[int]:
        """Return the approved builds among `build_ids` that hold a record now."""
        ...

    async def count_record_holders(self) -> int:
        """Count the approved builds that hold a record now."""
        ...

    async def pattern_holders(self, tag_ids: Sequence[int]) -> Mapping[int, Sequence[int]]:
        """Distinct approved all-time holders by pattern, newest build first."""
        ...

    async def catalogue_offset(self, title_id: int, *, filters: RecordListFilters) -> int | None: ...

    async def list_published_records(
        self,
        *,
        selector: PageSelector,
        sort: RecordListSort,
        filters: RecordListFilters,
        page_size: int,
        group_by: RecordGrouping | None = None,
    ) -> RecordPage[ListedResult]: ...

    async def record_category_choices(self, *, filters: RecordListFilters) -> RecordCategoryChoices: ...

    async def publication_marker(self) -> Hashable:
        """Return a value that changes whenever records are published or a release alias moves."""
        ...

    async def list_holder_changes(self, *, filters: RecordListFilters, limit: int) -> tuple[RecordHolderChange, ...]:
        """Return the latest holder changes of live records, newest first."""
        ...


class RecordDiagnosticsRepository(Protocol):
    """Gaps, stored records and drift for staff."""

    async def list_gaps(self, *, kind: BuildKind | None = None) -> Sequence[RecordGap]: ...

    async def list_title_gaps(self, *, kind: BuildKind | None = None) -> Sequence[RecordNameDiagnostic]: ...

    async def stored_record(self, title_id: int, version: str = "all_time") -> StoredRecord | None: ...

    async def list_drift(self, *, selector: PageSelector, page_size: int) -> Page[RecordDrift]: ...


class RangeCoverage(Protocol):
    """A registered door range query, as far as a record page links to it."""

    @property
    def edition(self) -> Edition: ...

    def covers(
        self, identity: CategoryIdentity, version_id: int | None, *, current_version_id: int | None = None
    ) -> bool:
        """Whether the query includes this door category at `version_id`.

        `current_version_id` is the edition's up-to-date release, for queries that follow it.
        """
        ...


class DoorRangeRegistry(Protocol):
    async def list_registered(self) -> Sequence[tuple[int, RangeCoverage]]:
        """Return every registered door range query with its ID, oldest first."""
        ...


class PublicRecordUnitOfWork(ReadUnitOfWork, Protocol):
    @property
    def record_settings(self) -> RecordVersionReader: ...

    @property
    def record_candidates(self) -> RecordCandidateRepository: ...

    @property
    def record_queries(self) -> RecordQueryRepository: ...

    @property
    def door_ranges(self) -> DoorRangeRegistry: ...

    @property
    def record_regions(self) -> DoorRegionReader: ...

    @property
    def record_spans(self) -> SpanRecordReader: ...


class RecordUnitOfWork(UnitOfWork, Protocol):
    @property
    def record_settings(self) -> RecordSettingsRepository: ...

    @property
    def record_queue(self) -> RecordQueue: ...

    @property
    def record_publication(self) -> RecordPublicationRepository: ...

    @property
    def record_queries(self) -> RecordQueryRepository: ...

    @property
    def record_diagnostics(self) -> RecordDiagnosticsRepository: ...

    @property
    def record_candidates(self) -> RecordCandidateRepository: ...
