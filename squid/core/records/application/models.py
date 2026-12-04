"""Application data transferred between record computation and persistence."""

from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import TYPE_CHECKING, Any, Self

from squid.core.builds.application.queries import PublicBuildMention, PublicBuildSummary
from squid.core.builds.domain import (
    ANY_DOOR_OPENING,
    DoorOpeningFilter,
    DoorOrientationLiteral,
    OpeningChoice,
    RestrictionTypeLiteral,
)
from squid.core.builds.domain.expansion import EXPANDABLE, EXPANSION_TAGS, DoorParameterization
from squid.core.builds.domain.expansion_evaluation import ExpansionDiagnostic, NormalizedExpansion, PointStatus
from squid.core.catalogue.domain.titles import CatalogueName
from squid.core.errors import DataIntegrityError
from squid.core.records.application.metrics import RecordHolderSummary, RecordMetric
from squid.core.records.domain import (
    BuildKind,
    Candidate,
    CandidateGap,
    DoorCategory,
    ExtenderCategory,
    FormattedTitle,
    RecordCriterion,
    RecordFact,
    RecordResolution,
    RecordVersionShortcut,
)
from squid.core.records.domain.categories import CategoryIdentity
from squid.core.records.domain.door_evidence import DoorRecordEvidence, LiveDoorConfiguration
from squid.core.records.domain.frontier import FrontierPeriod, FrontierPoint, FrontierResolution
from squid.core.records.domain.models import MaterializationSource, RecomputeTarget, RecordTagRole
from squid.core.records.domain.regions.openings import DoorWinningRegion
from squid.core.tags.domain import TagSemanticKind
from squid.core.versions.domain import Edition

if TYPE_CHECKING:
    from squid.core.records.application.computation.release_history import ReleasePeriod
    from squid.core.records.application.doors.live import DoorRecordQuery
    from squid.core.records.application.doors.region_computation import ComputedDoorRegions


@dataclass(frozen=True, slots=True)
class CandidateTag:
    """A tag value and the category threshold a candidate can satisfy.

    `assigned_value` is the build's actual value. `category_value` overrides it
    for category titles: a build three blocks wide can enter an at-most-four-wide
    category while keeping its measured width of three.
    """

    id: int
    kind: RecordTagRole
    name: str
    restriction_type: str | None = None
    stable_key: str | None = None
    value_type: str = "none"
    assigned_value: Decimal | str | bool | None = None
    category_value: Decimal | str | bool | None = None
    record_operator: str | None = None
    render_template: str = "{name}"
    display_unit: str | None = None
    display_scale: Decimal = Decimal(1)
    translations: tuple[tuple[str, str], ...] = ()
    title_rank: int | None = None
    edition: Edition | None = None

    @property
    def category_name(self) -> str:
        """Render the category threshold represented by this tag."""
        value = self.category_value if self.category_value is not None else self.assigned_value
        if value is None:
            return self.name
        if isinstance(value, Decimal):
            value *= self.display_scale
        rendered_value = _render_scalar(value)
        unit = self.display_unit or ""
        return self.render_template.format(name=self.name, value=rendered_value, unit=unit).strip()


@dataclass(frozen=True, slots=True)
class CandidateBuild:
    """An approved build plus the facts needed to derive its categories."""

    kind: BuildKind
    candidate: Candidate
    version_ids: frozenset[int]
    restrictions: tuple[CandidateTag, ...]
    types: tuple[CandidateTag, ...]
    door: DoorCategory | None = None
    extender: ExtenderCategory | None = None
    parameterization: DoorParameterization | None = None
    door_opening: tuple[int, int, int] | None = None
    editions: frozenset[Edition] = frozenset({"Java"})

    def configurations_at(self, opening: tuple[int, int, int], *, first_id: int = 0) -> Iterator[LiveDoorConfiguration]:
        """Yield point evidence with consecutive IDs, including unresolved branch claims."""
        build = self.candidate
        if self.parameterization is None:
            if self.door_opening == opening:
                yield LiveDoorConfiguration(
                    first_id,
                    build.build_id,
                    None,
                    PointStatus.SUPPORTED,
                    volume=build.fixed_volume,
                    minimum_volume=build.minimum_volume,
                    timing_variants=tuple(variant.values for variant in build.timing_variants),
                    completion_at=build.completion_at,
                )
            return

        point = NormalizedExpansion.from_source(self.parameterization).evaluate(opening)
        if not point.configurations:
            yield LiveDoorConfiguration(
                first_id, build.build_id, None, PointStatus.UNMAPPED, diagnostics=point.diagnostics
            )
        for id_, configuration in enumerate(point.configurations, first_id):
            branch = self.parameterization.branches[configuration.branch_index]
            date = min((c.completed_at for c in branch.completions if c.opening == opening), default=None)
            diagnostics = point.diagnostics + configuration.diagnostics
            if date is None:
                diagnostics += (
                    ExpansionDiagnostic(
                        f"branches[{configuration.branch_index}].completion_time",
                        "unverified_completion",
                        "No verified completion date for this configuration.",
                    ),
                )
            yield LiveDoorConfiguration(
                id_,
                build.build_id,
                configuration.branch_index,
                configuration.status,
                parameters=configuration.parameters,
                volume=configuration.volume,
                timing_variants=configuration.timing_variants,
                completion_at=date,
                diagnostics=diagnostics,
            )

    def for_edition(self, edition: Edition) -> CandidateBuild:
        """Keep only the tag predicates and pattern names available in this edition."""
        restrictions = tuple(tag for tag in self.restrictions if tag.edition in (None, edition))
        types = tuple(tag for tag in self.types if tag.edition in (None, edition))
        candidate = self.candidate
        expansion_keys = EXPANSION_TAGS if self.kind is BuildKind.DOOR else {EXPANDABLE}
        if any(tag.stable_key in expansion_keys and tag.edition == edition for tag in restrictions):
            candidate = replace(candidate, fixed_volume=None, minimum_volume=None)
        if types == self.types and restrictions == self.restrictions and candidate == self.candidate:
            return self
        names = tuple(tag.category_name for tag in types) or ("Regular",)
        return replace(
            self,
            types=types,
            restrictions=restrictions,
            candidate=candidate,
            door=replace(self.door, types=names) if self.door and types != self.types else self.door,
            extender=replace(self.extender, types=names) if self.extender and types != self.types else self.extender,
        )


@dataclass(frozen=True, slots=True)
class CategoryCandidates:
    """Candidates and presentation facts for one category."""

    identity: CategoryIdentity
    tags: tuple[CandidateTag, ...]
    category_text: FormattedTitle
    candidates: tuple[Candidate, ...]
    dimensions: tuple[int, ...]
    """Door opening axes or an extender's length, empty for a variable size."""
    source: MaterializationSource = MaterializationSource.EAGER


@dataclass(frozen=True, slots=True)
class FrontierEntrant:
    """A configuration with a measured volume or ranked timing."""

    build_id: int
    volume: int | None
    timings: tuple[int | None, ...]
    branch_index: int | None
    parameters: tuple[tuple[str, int], ...]
    completion_at: datetime | None


@dataclass(frozen=True, slots=True)
class ComputedRecordResult:
    """One record definition and its calculated outcome."""

    criterion: RecordCriterion
    version_id: int | None
    category: CategoryCandidates
    title: FormattedTitle
    resolution: RecordResolution
    history: tuple[HolderHistoryEntry, ...] = ()
    history_complete: bool = True
    door_evidence: DoorRecordEvidence | None = None
    frontier: FrontierResolution | None = None
    frontier_configurations: FrontierResolution | None = None
    frontier_history: tuple[FrontierPeriod, ...] = ()
    frontier_candidates: tuple[FrontierEntrant, ...] = ()

    def at_version(self, version_id: int | None) -> Self:
        """The same result for another version scope whose eligible builds are identical."""
        if version_id == self.version_id:
            return self
        evidence = self.door_evidence
        if evidence is not None:
            evidence = evidence.model_copy(update={"evaluation": replace(evidence.evaluation, version_id=version_id)})
        return replace(self, version_id=version_id, door_evidence=evidence)


@dataclass(frozen=True, slots=True)
class HolderHistoryEntry:
    """A reconstructed period in which one or more builds held a record."""

    build_ids: tuple[int, ...]
    held_from: datetime
    held_until: datetime | None


type ScopedCategory = tuple[int | None, str]
"""A category key within one version scope; a null version means all versions."""


@dataclass(frozen=True, slots=True)
class ComputationBatch:
    """The recomputed records of some categories of one build kind.

    `affected_categories` is the affected set. Records in it that `records` leaves out have
    no competitors and retire. `expected_changes` is set by a backstop: the categories
    pending changes account for, so a change outside them is drift.
    """

    rules_revision_id: int
    kind: BuildKind
    input_generation: int
    affected_categories: frozenset[ScopedCategory]
    records: tuple[ComputedRecordResult, ...]
    expected_changes: frozenset[ScopedCategory] | None = None
    full: bool = False
    door_regions: tuple[ComputedDoorRegions, ...] | None = None
    """Every active regional record query at this generation, or None when omitted from this batch."""
    release_periods: tuple[ReleasePeriod, ...] = ()
    """Release standings of every title whose category key is in `affected_categories`."""


@dataclass(frozen=True, slots=True)
class RecordGap:
    """A published record that missing facts could change, and those facts."""

    record_id: int
    catalogue_name: CatalogueName
    criterion: RecordCriterion
    build_ids: tuple[int, ...]
    fields: tuple[RecordFact, ...]
    build_kind: BuildKind


@dataclass(frozen=True, slots=True)
class RecordNameDiagnostic:
    """A record name with unknown or contradictory tags."""

    record_id: int
    title: str
    diagnostics: tuple[dict[str, str | list[str]], ...]
    build_kind: BuildKind


class RecordListSort(StrEnum):
    """A named display order for record listings.

    `ID` lists the newest results first. A result keeps its ID while it is
    updated, so `RECENTLY_CHANGED` orders by when its contents last changed.
    """

    CATEGORY = "category"
    ID = "id"
    RECENTLY_CHANGED = "recently_changed"
    TITLE = "title"


class RecordStatus(StrEnum):
    """Whether a current result is settled; `UNRESOLVED` results have gaps."""

    RESOLVED = "resolved"
    UNRESOLVED = "unresolved"


@dataclass(frozen=True, slots=True)
class RecordRelease:
    """A release by its number, such as 1.21.5 for major 1, minor 21 and patch 5."""

    version_id: int
    major: int
    minor: int
    patch: int

    def name(self, edition: Edition) -> str:
        """The release's catalogue name, such as `Java 1.21.5`."""
        return f"{edition} {self.major}.{self.minor}.{self.patch}"


@dataclass(frozen=True, slots=True)
class RecordReleaseAlias:
    """A named shortcut to a release, such as up_to_date or a server's name."""

    key: str
    release: RecordRelease


@dataclass(frozen=True, slots=True)
class RecordEditionReleases:
    """An edition's aliases and release coverage, newest first."""

    edition: Edition
    aliases: tuple[RecordReleaseAlias, ...]
    releases: tuple[RecordRelease, ...]
    standing_releases: tuple[RecordRelease, ...] = ()


@dataclass(frozen=True, slots=True)
class ReleaseRun:
    """Neighbouring releases, newest first, at which a title has the same holders and measurements.

    A release without a standing ends a run, so a run never spans a gap.
    """

    releases: tuple[RecordRelease, ...]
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
class RecordListFilters:
    """Filters for current results.

    Every given tag must be one of the record's patterns or restrictions, or, for a showcase tag,
    be on one of its current holders' builds.
    """

    build_kinds: tuple[BuildKind, ...] = ()
    criteria: tuple[RecordCriterion, ...] = ()
    version_scopes: tuple[RecordVersionShortcut, ...] = ()
    statuses: tuple[RecordStatus, ...] = ()
    tag_ids: tuple[int, ...] = ()
    tag_slugs: tuple[str, ...] = ()
    """Current or former slugs."""
    door_opening: DoorOpeningFilter = ANY_DOOR_OPENING
    """Setting any bound keeps only door records."""
    door_orientations: tuple[DoorOrientationLiteral, ...] = ()
    """Keeps only door records with one of these orientations."""
    edition: Edition | None = None
    version: str | None = None
    """A release ID, an edition-specific alias, or all_time."""
    exact_tags: bool = False
    """Also require every type and restriction of the record to be one of the given tags or patterns."""
    any_pattern_slugs: tuple[str, ...] = ()
    """Keeps records with at least one of these patterns."""
    unrestricted: bool = False
    """Keeps records without restrictions."""
    creator_name_ids: tuple[int, ...] = ()
    """Keeps records whose current holders' builds credit every one of these creator names."""

    @property
    def narrows_records(self) -> bool:
        """Whether a filter applies to records rather than to whole categories."""
        return bool(
            self.criteria
            or self.statuses
            or self.tag_ids
            or self.tag_slugs
            or self.exact_tags
            or self.door_orientations
            or self.any_pattern_slugs
            or self.unrestricted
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
class StandingHolder:
    """A build holding a title, with the measurements that won it."""

    build_id: int
    measurement: Mapping[str, object]
    """A metric snapshot: the fields `holder_metrics` renders, and `opening` and
    `configuration_ids` for an expandable door. A field is null when the winning
    configurations disagree on it."""


@dataclass(frozen=True, slots=True)
class StandingOutcome:
    """Who holds a title at a set of releases during a period.

    `history_complete` is false when an entrant has no completion date, so the
    reconstructed holder periods may be wrong. `frontier` holds the points of a
    frontier title. Its gaps are in `gaps`.
    """

    holders: tuple[StandingHolder, ...] = ()
    ties: tuple[int, ...] = ()
    gaps: tuple[CandidateGap, ...] = ()
    history_complete: bool = True
    frontier: FrontierResolution | None = None

    @property
    def holder_build_ids(self) -> tuple[int, ...]:
        return tuple(holder.build_id for holder in self.holders)

    def payload(self) -> dict[str, object]:
        """The JSON form stored in `record_timeline_outcomes`, with gaps sorted."""
        payload: dict[str, object] = {
            "holders": [{"build_id": h.build_id, "measurements": [dict(h.measurement)]} for h in self.holders],
            "ties": list(self.ties),
            "gaps": sorted([gap.build_id, gap.field.value] for gap in self.gaps),
            "history_complete": self.history_complete,
        }
        if self.frontier is not None:
            payload["points"] = [
                {
                    "volume": p.volume,
                    "timings": list(p.timings),
                    "holders": list(p.holder_ids),
                    "ties": list(p.tied_ids),
                }
                for p in self.frontier.points
            ]
        return payload

    @classmethod
    def from_payload(cls, payload: Mapping[str, Any]) -> Self:
        """Read a stored outcome. An empty payload is a retired standing."""
        holders: list[StandingHolder] = []
        for holder in payload.get("holders", ()):
            # Outcomes stored before f9725a71b keep one snapshot per winning
            # configuration. Keep only the measurements they agree on.
            first, *rest = holder["measurements"]
            agreed = {name: value for name, value in first.items() if all(s.get(name) == value for s in rest)}
            holders.append(StandingHolder(holder["build_id"], agreed))
        points = payload.get("points")
        return cls(
            tuple(holders),
            tuple(payload.get("ties", ())),
            tuple(CandidateGap(build_id, RecordFact(fact)) for build_id, fact in payload.get("gaps", ())),
            payload.get("history_complete", True),
            None
            if points is None
            else FrontierResolution(
                tuple(
                    FrontierPoint(p["volume"], tuple(p["timings"]), tuple(p["holders"]), tuple(p["ties"]))
                    for p in points
                )
            ),
        )


@dataclass(frozen=True, slots=True)
class TitleStanding:
    """A title's result in one scope: all-time when `version_id` is None, otherwise one release.

    A retired standing has an empty outcome. `published_at` is set when the standing was
    read as Squid published it, and `previous_publication_at` names the last publication
    that still had holders in this scope.
    """

    title_id: int
    version_id: int | None
    edition: Edition
    build_kind: BuildKind
    category_key: str
    criterion: RecordCriterion
    outcome: StandingOutcome
    catalogue_name: CatalogueName | None = None
    holders: tuple[PublicBuildMention, ...] = ()
    metrics: Mapping[str, RecordMetric] = field(default_factory=dict)
    history: tuple[RecordHolderPeriod, ...] = ()
    published_at: datetime | None = None
    publication_baseline: bool = False
    retired_at: datetime | None = None
    previous_publication_at: datetime | None = None
    changed_at: datetime | None = None
    """When Squid last published a change to the title, in any scope."""
    release: RecordRelease | None = None
    holder_since: datetime | None = None
    """When the current holders' period began, from completion dates."""
    refresh_pending: bool = False
    """Whether the kind has queued work that could still change the standing."""

    @property
    def holder_build_ids(self) -> tuple[int, ...]:
        return self.outcome.holder_build_ids

    @property
    def status(self) -> RecordStatus:
        return RecordStatus.UNRESOLVED if self.outcome.gaps else RecordStatus.RESOLVED

    @property
    def name(self) -> CatalogueName:
        """The catalogue name, which every standing read from storage has."""
        if self.catalogue_name is None:
            msg = "A record title has no name."
            raise DataIntegrityError(msg, context={"record_id": self.title_id})
        return self.catalogue_name


@dataclass(frozen=True, slots=True)
class ChoiceCount:
    """What one filter choice would list: its current records and the builds holding them.

    The record count depends on which categories the catalogue happens to hold, so pages lead
    with builds and show records only as a headline.
    """

    records: int
    builds: int


@dataclass(frozen=True, slots=True)
class RecordCategoryChoices:
    """What a category listing could be narrowed to, and what each choice would list.

    `matching` counts the listing itself. `kinds`, `criteria` (in `RecordCriterion` order) and `door_orientations` map each choice
    to its count; `openings` lists suggested door openings, and `creators` the creator
    names credited on a current holder. Each ignores its own filter so a listing can offer the
    alternatives.

    `tags` lists the published tags on matching records. Tag filters stack, so these counts
    keep them: each is what adding that tag would leave. Pattern counts ignore
    `any_pattern_slugs`, so each is what adding that pattern to the choice would include.
    Tags and creators come most builds first.
    """

    matching: ChoiceCount
    kinds: Mapping[BuildKind, ChoiceCount]
    criteria: Mapping[RecordCriterion, ChoiceCount]
    openings: tuple[OpeningChoice, ...]
    door_orientations: Mapping[DoorOrientationLiteral, ChoiceCount]
    tags: tuple[TagCount, ...]
    creators: tuple[CreatorCount, ...]


@dataclass(frozen=True, slots=True)
class TagCount:
    """The matching records with one tag; a showcase tag counts through current holders' builds."""

    slug: str
    name: str
    records: int
    builds: int
    role: TagSemanticKind
    restriction_type: RestrictionTypeLiteral | None
    """The group of a restriction; None for other roles."""


@dataclass(frozen=True, slots=True)
class CreatorCount:
    """The matching records whose current holders credit one creator name, and those builds."""

    id: int
    name: str
    records: int
    builds: int


@dataclass(frozen=True, slots=True)
class DoorOpeningSize:
    """A door opening in blocks; a flat opening is 1 deep."""

    width: int
    height: int
    depth: int


@dataclass(frozen=True, slots=True)
class PublishedRecordResult:
    """A record's current result, or a retired record's last name.

    `record_id` stays stable for the record's lifetime. `result_id` identifies the
    current result and stays the same while it is updated; it is `None` once the
    record retires, which happens when no build competes for it. `definition_id`
    identifies the record's wording under one rules revision.

    `metrics` are the first holder's measurements; co-holders match it on the
    criterion. `holder_since` is when the current holders' period began, which
    comes from completion dates, while `computed_at` is when the result last
    changed.
    """

    result_id: int | None
    definition_id: int
    record_id: int
    catalogue_name: CatalogueName
    criterion: RecordCriterion
    build_kind: BuildKind
    category_key: str
    holder_build_ids: tuple[int, ...]
    computed_at: datetime
    tied_build_ids: tuple[int, ...] = field(default=(), kw_only=True)
    gaps: tuple[CandidateGap, ...] = field(default=(), kw_only=True)
    last_checked_at: datetime | None = field(default=None, kw_only=True)
    refresh_pending: bool = field(default=False, kw_only=True)
    version_id: int | None = field(default=None, kw_only=True)
    release: str | None = field(default=None, kw_only=True)
    door_evidence: DoorRecordEvidence | None = field(default=None, kw_only=True)
    frontier: FrontierResolution | None = field(default=None, kw_only=True)
    frontier_history: tuple[FrontierPeriod, ...] = field(default=(), kw_only=True)
    frontier_configurations: FrontierResolution | None = field(default=None, kw_only=True)
    retired_at: datetime | None = field(default=None, kw_only=True)
    metrics: Mapping[str, RecordMetric] = field(default_factory=dict, kw_only=True)
    holder_since: datetime | None = field(default=None, kw_only=True)
    status: RecordStatus | None = field(init=False)
    """Null once the record retires."""
    edition: Edition = field(init=False)

    def __post_init__(self) -> None:
        status = None if self.result_id is None else RecordStatus.UNRESOLVED if self.gaps else RecordStatus.RESOLVED
        object.__setattr__(self, "status", status)
        object.__setattr__(self, "edition", CategoryIdentity.edition_from_key(self.category_key))


@dataclass(frozen=True, slots=True)
class GroupedStanding:
    """A standing listed under its category, named without its criterion.

    `series_name` also leaves out the door opening or extender length.
    """

    standing: TitleStanding
    category_name: CatalogueName
    series_name: CatalogueName
    door_opening: DoorOpeningSize | None = None


@dataclass(frozen=True, slots=True)
class PublicRecordSummary:
    """A record's current standing in a public list, with summaries of its visible holders.

    `release` is None for all-time. `holder_build_ids` keeps hidden holders' IDs.
    """

    record_id: int
    catalogue_name: CatalogueName
    criterion: RecordCriterion
    build_kind: BuildKind
    category_key: str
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
            category_key=standing.category_key,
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


@dataclass(frozen=True, slots=True)
class RecordCategorySummary:
    """A category's current records in one scope, one per criterion.

    `catalogue_name` is the records' name without its criterion term, and `changed_at` is
    the latest change among them. `door_opening` is null for other build kinds.
    `range_query_id` names a registered door range query whose widths include it.
    """

    build_kind: BuildKind
    edition: Edition
    category_key: str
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
            category_key=first.category_key,
            catalogue_name=records[0].category_name,
            changed_at=_latest(record.standing.changed_at for record in records),
            release=first.release,
            door_opening=records[0].door_opening,
            records=tuple(
                CategoryRecord(
                    standing.title_id,
                    standing.name,
                    standing.criterion,
                    {} if standing.criterion is RecordCriterion.FRONTIER else standing.metrics,
                    tuple(mentions[id] for id in standing.holder_build_ids if id in mentions),
                )
                for standing in (record.standing for record in records)
            ),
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
    series_key: str
    catalogue_name: CatalogueName
    changed_at: datetime | None
    records: tuple[SeriesRecord, ...]
    release: RecordRelease | None = None

    @classmethod
    def of(
        cls, series_key: str, records: tuple[GroupedStanding, ...], mentions: Mapping[int, PublicBuildMention]
    ) -> Self:
        first = records[0].standing
        return cls(
            build_kind=first.build_kind,
            edition=first.edition,
            series_key=series_key,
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
                    identity.length if (identity := CategoryIdentity.from_key(standing.category_key)) else None,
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


@dataclass(frozen=True, slots=True)
class RecordHolderPeriod:
    """A past or current holder period of a published record.

    `metrics` are the first holder's measurements from its current facts: each
    publication rewrites history, so past measurements are not kept.
    """

    build_ids: tuple[int, ...]
    held_from: datetime
    held_until: datetime | None
    metrics: Mapping[str, RecordMetric] = field(default_factory=dict)
    holders: tuple[RecordHolderSummary, ...] = ()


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
    """A published change of a live record's holders, as the ledger recorded it.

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
class RecordLedgerState:
    """What Squid published for a record from `published_at` until its next state.

    Unlike `RecordHolderPeriod`, the first holder's `metrics` are as published, not
    recomputed from current facts. `inline_name` is the current wording of the rules
    revision the state was published under. A retired state has no holders.
    """

    published_at: datetime
    retired: bool
    build_ids: tuple[int, ...]
    inline_name: str
    metrics: Mapping[str, RecordMetric] = field(default_factory=dict)
    frontier: FrontierResolution | None = None
    frontier_candidates: tuple[FrontierEntrant, ...] = ()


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
    `criteria` the other criteria of its category. `range_query_id` names a registered
    door range query whose widths include this record's opening, and `opening_regions`
    compares a smallest door record across opening sizes. `published_at` is set when
    the page shows what Squid published at that time. Hidden builds are left out. The
    REST API serializes this type as it is, so a new field changes the published contract.
    """

    record_id: int
    catalogue_name: CatalogueName
    build_kind: BuildKind
    criterion: RecordCriterion
    category_key: str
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
            category_key=standing.category_key,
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


def _render_scalar(value: Decimal | str | bool) -> str:
    if isinstance(value, Decimal):
        return format(value.normalize(), "f")
    if isinstance(value, bool):
        return str(value).lower()
    return value


@dataclass(frozen=True, slots=True)
class RebuildSummary:
    """What one or more batches published.

    `records` counts the recomputed records that have holders, `changed` those
    whose published result changed, and `retired` those left without competitors.
    `drift` counts backstop differences that no pending change explained.
    """

    run_ids: tuple[int, ...] = ()
    records: int = 0
    changed: int = 0
    retired: int = 0
    with_gaps: int = 0
    drift: int = 0

    def __add__(self, other: RebuildSummary) -> RebuildSummary:
        return RebuildSummary(
            self.run_ids + other.run_ids,
            self.records + other.records,
            self.changed + other.changed,
            self.retired + other.retired,
            self.with_gaps + other.with_gaps,
            self.drift + other.drift,
        )


@dataclass(frozen=True, slots=True)
class QueueProcessSummary:
    """The build kinds whose queued work was published."""

    kinds: tuple[BuildKind, ...]
    rebuild: RebuildSummary | None


@dataclass(frozen=True, slots=True)
class PriorPublication:
    """What is published now, as far as working out an affected set needs.

    `live` holds every category with a current result. `memberships` holds, for
    each build the batch changes, the live categories it was a member of.
    """

    live: frozenset[ScopedCategory] = frozenset()
    memberships: Mapping[int, frozenset[ScopedCategory]] = field(default_factory=dict)
    region_queries: tuple[DoorRecordQuery, ...] = ()


@dataclass(frozen=True, slots=True)
class RecomputeItem:
    """One queued request, as stored in `record_recompute_queue`."""

    id: int
    kind: BuildKind
    target: RecomputeTarget
    build_id: int | None
    record_id: int | None
    reasons: tuple[str, ...]
    enqueued_at: datetime
    attempts: int
    last_error: str | None
    claimed: bool


@dataclass(frozen=True, slots=True)
class RecordDrift:
    """A backstop difference: a published record the affected sets missed."""

    id: int
    record_id: int
    catalogue_name: CatalogueName | None
    run_id: int
    detected_at: datetime
    published: Mapping[str, object]
    computed: Mapping[str, object]


@dataclass(frozen=True, slots=True)
class RecordInspection:
    """A fresh computation of one record compared with what is published.

    `computed_*` comes from current builds and is not published. Members are the
    builds in the record's category; `gained` and `lost` compare them with the
    stored membership index. A computed record without holders would retire.
    """

    record_id: int
    catalogue_name: CatalogueName | None
    published_holder_ids: tuple[int, ...]
    computed_holder_ids: tuple[int, ...]
    published_gaps: tuple[CandidateGap, ...]
    computed_gaps: tuple[CandidateGap, ...]
    members_gained: tuple[int, ...]
    members_lost: tuple[int, ...]
    published_frontier: FrontierResolution | None = None
    computed_frontier: FrontierResolution | None = None

    @property
    def matches(self) -> bool:
        return (
            self.published_holder_ids == self.computed_holder_ids
            and self.published_gaps == self.computed_gaps
            and self.published_frontier == self.computed_frontier
            and not self.members_gained
            and not self.members_lost
        )
