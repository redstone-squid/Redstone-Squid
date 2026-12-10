"""Filters, summaries and details returned by public record queries."""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime
from enum import StrEnum
from typing import Self

from squid.core.builds.application.queries import PublicBuildMention, PublicBuildSummary
from squid.core.builds.domain import (
    ANY_DOOR_OPENING,
    DoorOpeningFilter,
    DoorOrientationLiteral,
    ExtenderDirectionLiteral,
    RestrictionTypeLiteral,
)
from squid.core.catalogue.domain.titles import CatalogueName
from squid.core.filters import MatchMode, SetMatchMode
from squid.core.records.application.metrics import RecordHolderSummary, RecordMetric
from squid.core.records.application.standings import RecordHolderPeriod, RecordStatus, TitleStanding
from squid.core.records.domain import BuildKind, CandidateGap, RecordCriterion, RecordVersionShortcut
from squid.core.records.domain.categories import ContenderSearch
from squid.core.records.domain.frontier import FrontierResolution
from squid.core.records.domain.models import RecordRelease
from squid.core.records.domain.regions.openings import DoorWinningRegion
from squid.core.versions.domain import Edition, ReleaseRange


class RecordListSort(StrEnum):
    """A named display order for record listings.

    `ID` lists the newest results first. A result keeps its ID while it is
    updated, so `RECENTLY_CHANGED` orders by when its contents last changed.
    """

    CATEGORY = "category"
    ID = "id"
    RECENTLY_CHANGED = "recently_changed"
    TITLE = "title"


@dataclass(frozen=True, slots=True)
class RecordReleaseAlias:
    """A named shortcut to a release, such as up_to_date or a server's name."""

    key: str
    release: RecordRelease


@dataclass(frozen=True, slots=True)
class RecordEditionReleases:
    """An edition's aliases and the releases with current standings, newest first."""

    edition: Edition
    aliases: tuple[RecordReleaseAlias, ...]
    releases: tuple[RecordRelease, ...]


@dataclass(frozen=True, slots=True)
class ReleaseRun:
    """Neighbouring releases, newest first, at which a title has the same holders and measurements.

    A release without a standing ends a run, so a run never spans a gap.
    """

    releases: tuple[RecordRelease, ...]
    span: ReleaseRange
    holder_build_ids: tuple[int, ...]
    metrics: Mapping[str, RecordMetric] = field(default_factory=dict)
    holders: tuple[PublicBuildMention, ...] = ()
    """Public holders, following `holder_build_ids`."""


@dataclass(frozen=True, slots=True)
class BuildCategoryLinks:
    """The record category a build competes in with all its restrictions, in one edition.

    `records` lists the category's titles in criterion order, whether or not the build holds
    them, and is empty when no title was ever computed for it.
    """

    edition: Edition
    contenders: ContenderSearch | None
    records: tuple[RecordCriterionTab, ...] = ()


@dataclass(frozen=True, slots=True)
class RecordCriterionTab:
    """One criterion of a record's category."""

    record_id: int
    criterion: RecordCriterion
    catalogue_name: CatalogueName


@dataclass(frozen=True, slots=True)
class RecordListFilters:
    """Filters for current results.

    Tag filters match patterns and restrictions on the category and showcase tags on current holders' builds.
    """

    query: str = ""
    build_kinds: tuple[BuildKind, ...] = ()
    criteria: tuple[RecordCriterion, ...] = ()
    version_scope: RecordVersionShortcut = RecordVersionShortcut.ALL_TIME
    statuses: tuple[RecordStatus, ...] = ()
    tag_ids: tuple[int, ...] = ()
    tag_slugs: tuple[str, ...] = ()
    """Current or former slugs."""
    door_opening: DoorOpeningFilter = ANY_DOOR_OPENING
    """Setting any bound keeps only door records."""
    door_orientations: tuple[DoorOrientationLiteral, ...] = ()
    """Keeps only door records with one of these orientations."""
    extender_directions: tuple[ExtenderDirectionLiteral, ...] = ()
    """Keeps only extender records with one of these directions."""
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
    measurements: tuple[tuple[str, int | None, int | None], ...] = ()
    """Inclusive bounds applied together to a current holder build."""

    @property
    def narrows_records(self) -> bool:
        """Whether a filter applies to records rather than to whole categories."""
        return bool(
            self.criteria
            or self.measurements
            or self.statuses
            or self.tag_ids
            or self.tag_slugs
            or self.door_orientations
            or self.extender_directions
            or self.pattern_slugs
            or self.pattern_match is SetMatchMode.EXACT
            or self.restriction_slugs
            or self.restriction_match is SetMatchMode.EXACT
            or self.creator_name_ids
        )


ALL_RECORDS = RecordListFilters()


class RecordCategorySort(StrEnum):
    """Display orders for record categories.

    `CATALOGUE` puts fewer restrictions and smaller openings first, as the rules list them.
    `RECENTLY_CHANGED` orders by the latest change to any of the category's results.
    """

    CATALOGUE = "catalogue"
    RECENTLY_CHANGED = "recently_changed"


@dataclass(frozen=True, slots=True)
class RecordFilterOption:
    """A selectable tag slug or creator alias ID, with its display name.

    An unavailable option matches nothing once the listing's other filters apply.
    """

    value: str
    name: str
    restriction_type: RestrictionTypeLiteral | None = None
    available: bool = True


@dataclass(frozen=True, slots=True)
class RecordCategoryChoices:
    """What a category listing could be narrowed to.

    Each choice ignores its own filter, so a listing can offer the alternatives. Patterns and
    restrictions list every one used in the listing's edition, release and build kinds, so a
    filter can keep its options in place and mark the unavailable ones. Tags and creator names
    list only available options: `tags` holds showcase tags on current holders' builds, and
    `creators` the names credited on them. Options come in name order.
    """

    criteria: tuple[RecordCriterion, ...]
    openings: tuple[str, ...]
    door_orientations: tuple[DoorOrientationLiteral, ...]
    extender_directions: tuple[ExtenderDirectionLiteral, ...]
    patterns: tuple[RecordFilterOption, ...]
    restrictions: tuple[RecordFilterOption, ...]
    tags: tuple[RecordFilterOption, ...]
    creators: tuple[RecordFilterOption, ...]


@dataclass(frozen=True, slots=True)
class DoorOpeningSize:
    """A door opening in blocks; a flat opening is 1 deep."""

    width: int
    height: int
    depth: int


@dataclass(frozen=True, slots=True)
class GroupedStanding:
    """A standing listed under its category, named without its criterion.

    `series_name` also leaves out the door opening or extender length.
    """

    standing: TitleStanding
    category_name: CatalogueName
    series_name: CatalogueName
    door_opening: DoorOpeningSize | None = None
    search_match: bool = False


@dataclass(frozen=True, slots=True)
class PublicRecordSummary:
    """A record's current standing in a public list, with summaries of its visible holders.

    `release` is None for all-time. `holder_build_ids` keeps hidden holders' IDs.
    """

    record_id: int
    catalogue_name: CatalogueName
    criterion: RecordCriterion
    build_kind: BuildKind
    category_id: int
    edition: Edition
    release: RecordRelease | None
    status: RecordStatus
    holder_build_ids: tuple[int, ...]
    holders: tuple[RecordHolderSummary, ...]
    tied_build_ids: tuple[int, ...] = ()
    metrics: Mapping[str, RecordMetric] = field(default_factory=dict)
    frontier: FrontierResolution | None = None
    holder_since: datetime | None = None
    changed_at: datetime | None = None
    refresh_pending: bool = False

    @classmethod
    def from_standing(cls, standing: TitleStanding, builds: Mapping[int, PublicBuildSummary]) -> Self:
        """Attach summaries of the holders present in `builds`; hidden holders are left out."""
        return cls(
            record_id=standing.title_id,
            catalogue_name=standing.name,
            criterion=standing.criterion,
            build_kind=standing.build_kind,
            category_id=standing.category_id,
            edition=standing.edition,
            release=standing.release,
            status=standing.status,
            holder_build_ids=standing.holder_build_ids,
            holders=tuple(
                RecordHolderSummary.from_build(builds[id]) for id in standing.holder_build_ids if id in builds
            ),
            tied_build_ids=standing.outcome.ties,
            metrics={} if standing.criterion is RecordCriterion.FRONTIER else standing.metrics,
            frontier=standing.outcome.frontier,
            holder_since=standing.holder_since,
            changed_at=standing.changed_at,
            refresh_pending=standing.refresh_pending,
        )


@dataclass(frozen=True, slots=True)
class CategoryRecord:
    record_id: int
    catalogue_name: CatalogueName
    criterion: RecordCriterion
    metrics: Mapping[str, RecordMetric]
    holders: tuple[PublicBuildMention, ...]
    search_match: bool = False

    @classmethod
    def of(cls, record: GroupedStanding, mentions: Mapping[int, PublicBuildMention]) -> Self:
        standing = record.standing
        return cls(
            standing.title_id,
            standing.name,
            standing.criterion,
            {} if standing.criterion is RecordCriterion.FRONTIER else standing.metrics,
            tuple(mentions[id] for id in standing.holder_build_ids if id in mentions),
            record.search_match,
        )


@dataclass(frozen=True, slots=True)
class RecordCategorySummary:
    """A category's current records in one scope, one per criterion.

    `catalogue_name` is the records' name without its criterion term, and `changed_at` is
    the latest change among them. `door_opening` is null for other build kinds.
    `range_query_id` names a registered door range query whose widths include it.
    """

    build_kind: BuildKind
    edition: Edition
    category_id: int
    catalogue_name: CatalogueName
    changed_at: datetime | None
    records: tuple[CategoryRecord, ...]
    door_opening: DoorOpeningSize | None = None
    range_query_id: int | None = None
    release: RecordRelease | None = None

    @classmethod
    def of(cls, records: tuple[GroupedStanding, ...], mentions: Mapping[int, PublicBuildMention]) -> Self:
        first = records[0].standing
        return cls(
            build_kind=first.build_kind,
            edition=first.edition,
            category_id=first.category_id,
            catalogue_name=records[0].category_name,
            changed_at=_latest(record.standing.changed_at for record in records),
            release=first.release,
            door_opening=records[0].door_opening,
            records=tuple(CategoryRecord.of(record, mentions) for record in records),
        )


def _latest(moments: Iterable[datetime | None]) -> datetime | None:
    return max((moment for moment in moments if moment is not None), default=None)


@dataclass(frozen=True, slots=True)
class SeriesFrontierPoint:
    """One point of a frontier record in a series, with the holders the reader can see."""

    volume: int | None
    timings: tuple[int | None, ...]
    holders: tuple[PublicBuildMention, ...]


@dataclass(frozen=True, slots=True)
class SeriesRecord:
    """One size's record in a series.

    `door_opening` names a door's size and `length` an extender's; both are null for other kinds.
    `frontier` lists a frontier record's points, smallest first, and is empty for other criteria.
    """

    record_id: int
    catalogue_name: CatalogueName
    criterion: RecordCriterion
    metrics: Mapping[str, RecordMetric]
    holders: tuple[PublicBuildMention, ...]
    holder_since: datetime | None
    door_opening: DoorOpeningSize | None
    length: int | None
    frontier: tuple[SeriesFrontierPoint, ...] = ()


@dataclass(frozen=True, slots=True)
class RecordSeries:
    """The current records of categories that differ only in size, smallest first.

    `catalogue_name` names the series without its criterion or size, such as "Seamless Piston
    Door". `changed_at` is the latest change among its records.
    """

    build_kind: BuildKind
    edition: Edition
    series_id: int
    """The lowest category ID among the listed categories of the series."""
    catalogue_name: CatalogueName
    changed_at: datetime | None
    records: tuple[SeriesRecord, ...]
    release: RecordRelease | None = None

    @classmethod
    def of(
        cls, series_id: int, records: tuple[GroupedStanding, ...], mentions: Mapping[int, PublicBuildMention]
    ) -> Self:
        first = records[0].standing
        return cls(
            build_kind=first.build_kind,
            edition=first.edition,
            series_id=series_id,
            catalogue_name=records[0].series_name,
            changed_at=_latest(record.standing.changed_at for record in records),
            release=first.release,
            records=tuple(
                SeriesRecord(
                    standing.title_id,
                    standing.name,
                    standing.criterion,
                    {} if standing.criterion is RecordCriterion.FRONTIER else standing.metrics,
                    tuple(mentions[id] for id in standing.holder_build_ids if id in mentions),
                    standing.holder_since,
                    record.door_opening,
                    standing.category.length,
                    tuple(
                        SeriesFrontierPoint(
                            point.volume,
                            point.timings,
                            tuple(mentions[id] for id in point.holder_ids if id in mentions),
                        )
                        for point in (standing.outcome.frontier.points if standing.outcome.frontier else ())
                    ),
                )
                for record in records
                for standing in (record.standing,)
            ),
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
    """A published change of a live title's holders, as the publication archive recorded it.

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
class OpeningRegions:
    """Who holds a door category's smallest record at each opening size.

    The regions come from the last exact comparison. `builds` holds their public holders;
    a region whose holders are all hidden names none of them.
    """

    regions: tuple[DoorWinningRegion, ...]
    builds: tuple[PublicBuildSummary, ...]


@dataclass(frozen=True, slots=True)
class RecordViewer:
    subscription_id: int | None


@dataclass(frozen=True, slots=True)
class PublicRecordDetail:
    """A record's standing in one scope, with the public builds it names.

    `release` is None for all-time. A scope without holders has `retired_at`, and
    `history` still shows who held it last. `contender_builds` are the non-holders
    named by `gaps`: builds that could take the record once their missing facts are
    known. `releases` lists the title's runs of releases with the same outcome, and
    `criteria` the other criteria of its category, and `contenders` the builds listing that
    competes in it, when the listing can say it. `range_query_id` names a registered
    door range query whose widths include this record's opening, and `opening_regions`
    compares a smallest door record across opening sizes. `published_at` is set when
    the page shows what Squid published at that time. Hidden builds are left out. The
    REST API serializes this type as it is, so a new field changes the published contract.
    """

    record_id: int
    catalogue_name: CatalogueName
    build_kind: BuildKind
    criterion: RecordCriterion
    category_id: int
    edition: Edition
    release: RecordRelease | None
    holder_builds: tuple[PublicBuildSummary, ...]
    tied_builds: tuple[PublicBuildSummary, ...] = ()
    contender_builds: tuple[PublicBuildSummary, ...] = ()
    gaps: tuple[CandidateGap, ...] = ()
    metrics: Mapping[str, RecordMetric] = field(default_factory=dict)
    frontier: FrontierResolution | None = None
    holder_since: datetime | None = None
    history: tuple[RecordHolderPeriod, ...] = ()
    releases: tuple[ReleaseRun, ...] = ()
    criteria: tuple[RecordCriterionTab, ...] = ()
    changed_at: datetime | None = None
    """When Squid last published a change to this title."""
    refresh_pending: bool = False
    retired_at: datetime | None = None
    published_at: datetime | None = None
    previous_publication_at: datetime | None = None
    viewer: RecordViewer | None = None
    range_query_id: int | None = None
    opening_regions: OpeningRegions | None = None
    contenders: ContenderSearch | None = None

    @property
    def holder_build_ids(self) -> tuple[int, ...]:
        return tuple(build.id for build in self.holder_builds)

    @classmethod
    def from_standing(
        cls,
        standing: TitleStanding,
        builds: Mapping[int, PublicBuildSummary],
        releases: tuple[ReleaseRun, ...] = (),
    ) -> Self:
        """Attach public summaries, leaving out builds missing from `builds`."""
        outcome = standing.outcome
        holders = set(outcome.holder_build_ids)
        priority = standing.criterion.comparison_fields(standing.build_kind)
        open_period = standing.history[-1] if standing.history else None
        return cls(
            record_id=standing.title_id,
            catalogue_name=standing.name,
            build_kind=standing.build_kind,
            criterion=standing.criterion,
            category_id=standing.category_id,
            edition=standing.edition,
            release=standing.release,
            holder_builds=tuple(builds[id] for id in outcome.holder_build_ids if id in builds),
            tied_builds=tuple(builds[id] for id in outcome.ties if id in builds),
            contender_builds=tuple(
                builds[id]
                for id in dict.fromkeys(gap.build_id for gap in outcome.gaps if gap.build_id not in holders)
                if id in builds
            ),
            gaps=tuple(sorted(outcome.gaps, key=lambda gap: priority.index(gap.field))),
            metrics={} if standing.criterion is RecordCriterion.FRONTIER else standing.metrics,
            frontier=outcome.frontier,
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
                for period in standing.history
            ),
            releases=releases,
            retired_at=standing.retired_at,
            published_at=standing.published_at,
            previous_publication_at=standing.previous_publication_at,
        )
