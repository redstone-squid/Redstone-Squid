"""Filters, summaries and details returned by public record queries."""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime
from enum import StrEnum
from itertools import islice
from typing import Self, override

from squid.core.builds.application.queries import PublicBuildMention, PublicBuildSummary, TileableSummary
from squid.core.builds.domain import (
    ANY_DOOR_OPENING,
    AttachmentKind,
    DoorOpeningFilter,
    DoorOrientation,
    ExtenderDirectionLiteral,
    RestrictionTypeLiteral,
)
from squid.core.builds.domain.door_openings import DoorAtOpening
from squid.core.builds.domain.expansion import ExpansionFormulas
from squid.core.builds.domain.models import BuildKind
from squid.core.builds.domain.openings import Opening
from squid.core.catalogue.domain.titles import CatalogueName
from squid.core.filters import MatchMode, MeasurementBounds, SetMatchMode
from squid.core.pagination import Page
from squid.core.records.application.metrics import RecordHolderSummary, RecordMetric
from squid.core.records.application.results import RecordHolderPeriod, RecordInScope, RecordStatus
from squid.core.records.domain import MissingFact, RecordCriterion, RecordVersionShortcut
from squid.core.records.domain.categories import CategoryIdentity, CategorySearch, DoorShape
from squid.core.records.domain.frontier import Frontier
from squid.core.records.domain.holdings import MultiSizeRecordRef, RecordRef
from squid.core.records.domain.models import RecordRelease
from squid.core.records.domain.regions.openings import DoorRegionResult, WinningSizes
from squid.core.schematics.domain.flight import Flight
from squid.core.tags.domain.models import PatternGroup, TagLink
from squid.core.tags.official import OFFICIAL_TAGS
from squid.core.versions.domain import Edition, ReleaseRange

_MOST_TRIED = 64
"""How many of a region's openings to try before giving up on finding one its conditions allow."""


class RecordListSort(StrEnum):
    """A named display order for record listings.

    `CATALOGUE` puts fewer restrictions and smaller sizes first, as the rules list them. `ID`
    lists the newest results first. A result keeps its ID while it is updated, so
    `RECENTLY_CHANGED` orders by when its contents last changed.
    """

    CATALOGUE = "catalogue"
    ID = "id"
    RECENTLY_CHANGED = "recently_changed"
    TITLE = "title"


class RecordGrouping(StrEnum):
    """Records a listing keeps together: one category's criteria, or one series' sizes.

    Groups follow the sort by their first record. In catalogue order, though, series with equally
    many restrictions go by how many records they have, most first. Inside a group, smaller sizes
    come first, then criteria in their usual order. A group never spans two pages.
    """

    CATEGORY = "category"
    SERIES = "series"


@dataclass(frozen=True, slots=True)
class RecordPage[ItemT](Page[ItemT]):
    """One page of records.

    `start` is the zero-based position of the first item and `pages` the number of pages at this
    page size; both are None for cursor pages. Grouped pages hold whole groups, so their sizes
    vary around the page size and `start` may differ from the offset requested. `multi_size_records` lists each
    series' records that cover many sizes, by series ID.
    """

    start: int | None = None
    pages: int | None = None
    multi_size_records: Mapping[int, tuple[MultiSizeRecordRef, ...]] = field(default_factory=dict)

    @override
    def with_items[T](self, items: Iterable[T]) -> RecordPage[T]:
        return RecordPage(
            tuple(items), self.total, self.next, self.prev, self.start, self.pages, self.multi_size_records
        )


@dataclass(frozen=True, slots=True)
class RecordReleaseAlias:
    """A named shortcut to a release, such as up_to_date or a server's name."""

    key: str
    release: RecordRelease


@dataclass(frozen=True, slots=True)
class RecordEditionReleases:
    """An edition's aliases and the releases with current results, newest first."""

    edition: Edition
    aliases: tuple[RecordReleaseAlias, ...]
    releases: tuple[RecordRelease, ...]
    searchable_scopes: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ReleaseRun:
    """Neighbouring releases, newest first, at which a record has the same holders and measurements.

    A release without a result ends a run, so a run never spans a gap.
    """

    releases: tuple[RecordRelease, ...]
    span: ReleaseRange
    holder_build_ids: tuple[int, ...]
    metrics: Mapping[str, RecordMetric] = field(default_factory=dict)
    holders: tuple[PublicBuildMention, ...] = ()
    """Public holders, following `holder_build_ids`."""


@dataclass(frozen=True, slots=True)
class RecordCriterionTab:
    """One criterion of a record's category."""

    record_id: int
    criterion: RecordCriterion
    catalogue_name: CatalogueName


@dataclass(frozen=True, slots=True)
class RecordVariant:
    """One choice for a part of a record's category, and the record it opens.

    `record` is null when no build qualifies for the resulting category. A selected restriction
    opens the record without it; any other selected choice opens the record itself. `replaces`
    names the other tiers of a restriction that choosing it drops.
    """

    value: str
    name: str
    record: RecordCriterionTab | None
    selected: bool = False
    replaces: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class RecordVariants:
    """The records one change away from a record, by the part of its category that changes.

    Each opens at the same criterion, or at the category's default one if it lacks that. Sizes
    are door openings or extender lengths, and a pattern choice is a whole set of patterns.
    Restrictions include those that no build here meets; the other lists leave them out.
    """

    sizes: tuple[RecordVariant, ...]
    orientations: tuple[RecordVariant, ...]
    patterns: tuple[RecordVariant, ...]
    restrictions: tuple[RecordVariant, ...]


@dataclass(frozen=True, slots=True)
class RecordListFilters:
    """Filters for current results.

    Tag filters match patterns and restrictions on the category and showcase tags on current holders' builds.
    """

    query: str = ""
    record_ids: tuple[int, ...] = ()
    build_kinds: tuple[BuildKind, ...] = ()
    criteria: tuple[RecordCriterion, ...] = ()
    version_scope: RecordVersionShortcut = RecordVersionShortcut.ALL_TIME
    statuses: tuple[RecordStatus, ...] = ()
    tag_ids: tuple[int, ...] = ()
    tag_slugs: tuple[str, ...] = ()
    """Current or former slugs."""
    door_opening: DoorOpeningFilter = ANY_DOOR_OPENING
    """Setting any bound keeps only door records."""
    door_orientations: tuple[DoorOrientation, ...] = ()
    """Keeps only door records with one of these orientations."""
    extender_directions: tuple[ExtenderDirectionLiteral, ...] = ()
    """Keeps only extender records with one of these directions."""
    flight: Flight | None = None
    """Keeps only flying machine records of this category."""
    edition: Edition | None = None
    version: str | None = None
    """A release ID, an edition-specific alias, or all_time."""
    pattern_slugs: tuple[str, ...] = ()
    pattern_match: SetMatchMode = SetMatchMode.ANY
    restriction_slugs: tuple[str, ...] = ()
    restriction_match: SetMatchMode = SetMatchMode.ALL
    """ANY and ALL accept stronger tiers of a chosen restriction. EXACT with no slugs keeps unrestricted records."""
    creator_name_ids: tuple[int, ...] = ()
    """Creator names on one current holder build."""
    creator_match: SetMatchMode = SetMatchMode.ANY
    tag_match: MatchMode = MatchMode.ALL
    measurements: MeasurementBounds = ()
    """Inclusive bounds applied together to a current holder build."""
    attachments: tuple[AttachmentKind, ...] = ()
    """Media the holder build within `measurements` must have, all of it."""

    @property
    def narrows_records(self) -> bool:
        """Whether a filter applies to records rather than to whole categories."""
        return bool(
            self.record_ids
            or self.criteria
            or self.measurements
            or self.attachments
            or self.statuses
            or self.tag_ids
            or self.tag_slugs
            or self.door_orientations
            or self.extender_directions
            or self.flight
            or self.pattern_slugs
            or self.pattern_match is SetMatchMode.EXACT
            or self.restriction_slugs
            or self.restriction_match is SetMatchMode.EXACT
            or self.creator_name_ids
        )

    @property
    def narrows_holders(self) -> bool:
        """Whether a filter depends on a record's result rather than on its category or criterion."""
        return bool(
            self.record_ids
            or self.statuses
            or self.tag_ids
            or self.tag_slugs
            or self.creator_name_ids
            or self.measurements
            or self.attachments
        )


ALL_RECORDS = RecordListFilters()


@dataclass(frozen=True, slots=True)
class RecordFilterOption:
    """A selectable tag slug or creator alias ID, with its display name.

    An unavailable option matches nothing once the listing's other filters apply.
    """

    value: str
    name: str
    restriction_type: RestrictionTypeLiteral | None = None
    available: bool = True
    pattern_group: PatternGroup | None = None


@dataclass(frozen=True, slots=True)
class RecordCategoryChoices:
    """What a record listing could be narrowed to.

    Each choice ignores its own filter, so a listing can offer the alternatives. Patterns and
    restrictions list every one used in the listing's edition, release and build kinds, so a
    filter can keep its options in place and mark the unavailable ones. Tags and creator names
    list only available options: `tags` holds showcase tags on current holders' builds, and
    `creators` the names credited on them. `attachments` holds media that some matching holder
    has beside the media already required. Options come in name order.
    """

    criteria: tuple[RecordCriterion, ...]
    openings: tuple[str, ...]
    door_orientations: tuple[DoorOrientation, ...]
    extender_directions: tuple[ExtenderDirectionLiteral, ...]
    extender_lengths: tuple[int, ...]
    flights: tuple[Flight, ...]
    patterns: tuple[RecordFilterOption, ...]
    restrictions: tuple[RecordFilterOption, ...]
    tags: tuple[RecordFilterOption, ...]
    creators: tuple[RecordFilterOption, ...]
    attachments: tuple[AttachmentKind, ...]
    series_criterion: RecordCriterion
    """Preferred criterion when the visitor opens a series without choosing one."""

    def localized(self) -> Self:
        """Name official tags in the reader's language. Shared answers keep the stored names."""
        patterns, restrictions, tags = (
            tuple(replace(option, name=OFFICIAL_TAGS.label(option.name)) for option in options)
            for options in (self.patterns, self.restrictions, self.tags)
        )
        return replace(self, patterns=patterns, restrictions=restrictions, tags=tags)


@dataclass(frozen=True, slots=True)
class DoorOpeningSize:
    """A door opening in blocks; a flat opening is 1 deep."""

    width: int
    height: int
    depth: int

    @classmethod
    def from_category(cls, category: CategoryIdentity) -> Self | None:
        """The opening of a door category, or None for other kinds and variable sizes."""
        opening = category.shape.opening if isinstance(category.shape, DoorShape) else None
        return cls(*opening) if opening else None


@dataclass(frozen=True, slots=True)
class ListedRecord:
    """A record in a listing, with the names its category and series go by.

    `category_name` leaves out the criterion, and `series_name` also the door opening or extender
    length. `series_id` is the lowest category ID in the series, whatever the filters.
    """

    record: RecordInScope
    category_name: CatalogueName
    series_id: int
    series_name: CatalogueName


@dataclass(frozen=True, slots=True, kw_only=True)
class PublicRecordSummary(RecordRef):
    """A record's current result in a public list, with summaries of its visible holders.

    `holder_build_ids` keeps hidden holders' IDs. Records of one
    category share `category_id` and `category_name`, which leaves out the criterion; records
    of one series share `series_id` and `series_name`, which also leaves out the size.
    `door_opening` and `length` give a door's or an extender's size.
    """

    criterion: RecordCriterion
    build_kind: BuildKind
    category_id: int
    category_name: CatalogueName
    series_id: int
    series_name: CatalogueName
    status: RecordStatus
    holder_build_ids: tuple[int, ...]
    holders: tuple[RecordHolderSummary, ...]
    door_opening: DoorOpeningSize | None = None
    length: int | None = None
    tied_build_ids: tuple[int, ...] = ()
    metrics: Mapping[str, RecordMetric] = field(default_factory=dict)
    frontier: Frontier | None = None
    holder_since: datetime | None = None
    changed_at: datetime | None = None
    refresh_pending: bool = False

    @classmethod
    def from_listed(cls, listed: ListedRecord, builds: Mapping[int, PublicBuildSummary]) -> Self:
        """Attach summaries of the holders present in `builds`; hidden holders are left out."""
        result = listed.record
        return cls(
            record_id=result.record_id,
            catalogue_name=result.name,
            criterion=result.criterion,
            build_kind=result.build_kind,
            category_id=result.category_id,
            category_name=listed.category_name,
            series_id=listed.series_id,
            series_name=listed.series_name,
            door_opening=DoorOpeningSize.from_category(result.category),
            length=result.category.length,
            edition=result.edition,
            release=result.release,
            status=result.status,
            holder_build_ids=result.holder_build_ids,
            holders=tuple(RecordHolderSummary.from_build(builds[id]) for id in result.holder_build_ids if id in builds),
            tied_build_ids=result.result.ranking.tied_ids,
            metrics={} if result.criterion is RecordCriterion.FRONTIER else result.metrics,
            frontier=result.result.frontier,
            holder_since=result.holder_since,
            changed_at=result.changed_at,
            refresh_pending=result.refresh_pending,
        )


class RecordHolderChangeKind(StrEnum):
    """What a holder change did.

    `new` is a record gaining its first holders, or regaining holders after it retired.
    `tied` adds holders beside at least one previous holder. `broken` replaces every
    previous holder.
    """

    NEW = "new"
    TIED = "tied"
    BROKEN = "broken"
    JOINED_FRONTIER = "joined_frontier"


@dataclass(frozen=True, slots=True)
class RecordHolderChange:
    """A published change of a live record's holders, as the publication archive recorded it.

    `metrics` and `previous_metrics` are the first holder's measurements as published on
    each side; a new record has no previous side. `holders` and `previous_holders`
    summarize the builds that are still public.
    """

    record_id: int
    catalogue_name: CatalogueName
    criterion: RecordCriterion
    build_kind: BuildKind
    edition: Edition
    published_at: datetime
    holder_build_ids: tuple[int, ...]
    previous_holder_build_ids: tuple[int, ...]
    metrics: Mapping[str, RecordMetric] = field(default_factory=dict)
    previous_metrics: Mapping[str, RecordMetric] = field(default_factory=dict)
    holders: tuple[RecordHolderSummary, ...] = ()
    previous_holders: tuple[RecordHolderSummary, ...] = ()
    kind: RecordHolderChangeKind = field(init=False)

    def __post_init__(self) -> None:
        if self.criterion is RecordCriterion.FRONTIER:
            kind = RecordHolderChangeKind.JOINED_FRONTIER
        elif not self.previous_holder_build_ids:
            kind = RecordHolderChangeKind.NEW
        elif set(self.previous_holder_build_ids) & set(self.holder_build_ids):
            kind = RecordHolderChangeKind.TIED
        else:
            kind = RecordHolderChangeKind.BROKEN
        object.__setattr__(self, "kind", kind)

    def with_builds(self, builds: Mapping[int, PublicBuildSummary]) -> Self:
        def summaries(ids: tuple[int, ...]) -> tuple[RecordHolderSummary, ...]:
            return tuple(RecordHolderSummary.from_build(builds[id]) for id in ids if id in builds)

        return replace(
            self,
            holders=summaries(self.holder_build_ids),
            previous_holders=summaries(self.previous_holder_build_ids),
        )


@dataclass(frozen=True, slots=True)
class VolumeRange:
    """A door's volume in blocks at the smallest and largest openings of a region."""

    minimum: int
    maximum: int | None
    """Null when the region has no largest opening, or that one isn't measured."""


@dataclass(frozen=True, slots=True)
class HeldRegion:
    region: WinningSizes
    volume: VolumeRange | None
    """The holders' volume. Null when it isn't known, or every holder is hidden."""

    @classmethod
    def measure(
        cls,
        region: WinningSizes,
        builds: Mapping[int, PublicBuildSummary],
        formulas: Mapping[int, ExpansionFormulas],
    ) -> Self:
        """Measure the holders among `builds` at both ends of `region`, using the `formulas` of those that expand."""

        def volume(opening: Opening) -> int | None:
            volumes: list[int] = []
            for build_id in region.holder_ids:
                if (build := builds.get(build_id)) is None:
                    continue
                if (source := formulas.get(build_id)) is not None:
                    at = DoorAtOpening.from_formulas(source, opening)
                    known = None if at is None else at.volume
                elif isinstance(build.scaling, TileableSummary):
                    known = build.scaling.volume
                else:
                    known = build.volume
                if known is not None:
                    volumes.append(known)
            return min(volumes, default=None)

        nearest = islice(region.domain.openings(), _MOST_TRIED)
        first = next((opening for opening in nearest if region.contains(opening)), None)
        smallest = None if first is None else volume(first)
        if smallest is None:
            return cls(region, None)
        last = region.domain.last
        largest = volume(last) if last is not None and region.contains(last) else None
        return cls(region, VolumeRange(smallest, largest))


@dataclass(frozen=True, slots=True)
class OpeningRegions:
    """Who holds a door category's smallest record at each opening of a span.

    The regions come from the last exact comparison. `builds` holds their public holders;
    a region whose holders are all hidden names none of them. `unclear` are expandable doors
    that might also compete at openings their sources leave unclear.
    """

    regions: tuple[HeldRegion, ...]
    builds: tuple[PublicBuildSummary, ...]
    unclear: tuple[PublicBuildSummary, ...] = ()

    @classmethod
    def from_result(
        cls,
        result: DoorRegionResult,
        builds: Mapping[int, PublicBuildSummary],
        formulas: Mapping[int, ExpansionFormulas],
    ) -> Self:
        """Name and measure the builds of an exact comparison that `builds`, the public ones, holds."""
        holders = dict.fromkeys(build_id for region in result.regions for build_id in region.holder_ids)
        return cls(
            tuple(HeldRegion.measure(region, builds, formulas) for region in result.regions),
            tuple(builds[build_id] for build_id in holders if build_id in builds),
            tuple(builds[build_id] for build_id in result.unclear_build_ids if build_id in builds),
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class PublicMultiSizeRecord(MultiSizeRecordRef):
    """Who has the smallest door across a span of openings, such as every 3 high door.

    `openings` says who wins where. A `retired` record keeps its last winners.
    """

    openings: OpeningRegions
    tag_links: tuple[TagLink, ...]
    changed_at: datetime
    retired: bool


@dataclass(frozen=True, slots=True)
class SavedRecord:
    record_id: int
    published: bool
    """Whether it has a current result in the scope asked for."""


@dataclass(frozen=True, slots=True)
class SavedSize:
    """Who holds a door record at one opening. `record_id` is null when it is only calculated."""

    record_id: int | None
    holder_ids: tuple[int, ...]
    volume: int | None


@dataclass(frozen=True, slots=True)
class RecordViewer:
    subscription_id: int | None


@dataclass(frozen=True, slots=True, kw_only=True)
class PublicRecordDetail(RecordRef):
    """A record's result in one scope, with the public builds it names.

    A scope without holders has `retired_at`, and
    `history` still shows who held it last. `contender_builds` are the non-holders
    named by `gaps`: builds that could take the record once their missing facts are
    known. `releases` lists the record's runs of releases with the same outcome, and
    `criteria` the other criteria of its category, and `contenders` the builds listing that
    competes in it, when the listing can say it. `published_at` is set when the page shows what Squid published at that time. Hidden builds are left out. The
    REST API serializes this type as it is, so a new field changes the published contract.
    """

    build_kind: BuildKind
    criterion: RecordCriterion
    category_id: int
    holder_builds: tuple[PublicBuildSummary, ...]
    tag_links: tuple[TagLink, ...] = ()
    tied_builds: tuple[PublicBuildSummary, ...] = ()
    contender_builds: tuple[PublicBuildSummary, ...] = ()
    gaps: tuple[MissingFact, ...] = ()
    metrics: Mapping[str, RecordMetric] = field(default_factory=dict)
    frontier: Frontier | None = None
    holder_since: datetime | None = None
    history: tuple[RecordHolderPeriod, ...] = ()
    releases: tuple[ReleaseRun, ...] = ()
    criteria: tuple[RecordCriterionTab, ...] = ()
    changed_at: datetime | None = None
    """When Squid last published a change to this record."""
    refresh_pending: bool = False
    retired_at: datetime | None = None
    published_at: datetime | None = None
    previous_publication_at: datetime | None = None
    viewer: RecordViewer | None = None
    multi_size_records: tuple[MultiSizeRecordRef, ...] = ()
    contenders: CategorySearch | None = None

    @property
    def holder_build_ids(self) -> tuple[int, ...]:
        return tuple(build.id for build in self.holder_builds)

    @classmethod
    def from_result(
        cls,
        result: RecordInScope,
        builds: Mapping[int, PublicBuildSummary],
        releases: tuple[ReleaseRun, ...] = (),
    ) -> Self:
        """Attach public summaries, leaving out builds missing from `builds`."""
        ranking = result.result.ranking
        holders = set(ranking.holder_ids)
        priority = result.criterion.comparison_fields(result.build_kind)
        open_period = result.history[-1] if result.history else None
        return cls(
            record_id=result.record_id,
            catalogue_name=result.name,
            build_kind=result.build_kind,
            criterion=result.criterion,
            category_id=result.category_id,
            edition=result.edition,
            release=result.release,
            holder_builds=tuple(builds[id] for id in ranking.holder_ids if id in builds),
            tied_builds=tuple(builds[id] for id in ranking.tied_ids if id in builds),
            contender_builds=tuple(
                builds[id]
                for id in dict.fromkeys(gap.build_id for gap in ranking.gaps if gap.build_id not in holders)
                if id in builds
            ),
            gaps=tuple(sorted(ranking.gaps, key=lambda gap: priority.index(gap.field))),
            metrics={} if result.criterion is RecordCriterion.FRONTIER else result.metrics,
            frontier=result.result.frontier,
            holder_since=open_period.held_from
            if open_period is not None and open_period.held_until is None and set(open_period.build_ids) == holders
            else None,
            history=tuple(
                replace(
                    period,
                    holders=tuple(
                        RecordHolderSummary.from_build(builds[id]) for id in period.build_ids if id in builds
                    ),
                )
                for period in result.history
            ),
            releases=releases,
            retired_at=result.retired_at,
            published_at=result.published_at,
            previous_publication_at=result.previous_publication_at,
        )


@dataclass(frozen=True, slots=True)
class RecordOverviewRow:
    orientation: DoorOrientation
    restrictions: tuple[str, ...]
    records: tuple[PublicRecordSummary, ...]


@dataclass(frozen=True, slots=True)
class RecordOverview:
    rows: tuple[RecordOverviewRow, ...]
    editions: tuple[RecordEditionReleases, ...]
