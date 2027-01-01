"""Application queries for builds, shared by the bot, the API, and the worker."""

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Literal, Protocol, Self
from uuid import UUID

from pydantic import Field, TypeAdapter

from squid.core.actors import Actor, WorkerActor
from squid.core.answer_cache import AnswerCache, AnswerSharing
from squid.core.builds.domain import EMPTY_BUILD_FILTERS, BuildListFilters, BuildStatus, OpeningChoice
from squid.core.builds.domain.credits import CreditAttribution, CreditKind, CreditRole, NoOne, ProviderIdentity
from squid.core.builds.domain.door_form import ExpandableDoor, TileableDoor
from squid.core.builds.domain.door_openings import DoorAtOpening, OpeningAxisRange, OpeningCheck
from squid.core.builds.domain.expandable_size import OPENING_AXES
from squid.core.builds.domain.expansion import ExpansionFormulas
from squid.core.builds.domain.measurements import DoorMeasurements, EntranceSpec
from squid.core.builds.domain.models import (
    AttachmentKind,
    BuildKind,
    DoorOrientation,
    EditAccess,
    ExtenderDirectionLiteral,
    RestrictionTypeLiteral,
    SetMatchMode,
)
from squid.core.builds.domain.models import PublicBuildPreview as PublicBuildPreview
from squid.core.builds.domain.models import PublicBuildStatus as PublicBuildStatus
from squid.core.builds.domain.openings import Opening
from squid.core.builds.domain.timing import ENTRANCE_TIMINGS, EXTENDER_TIMINGS, TimingConvention
from squid.core.builds.domain.version_spec import VersionSpec
from squid.core.builds.errors import BuildNotFoundError
from squid.core.builds.history import BuildPublication, HistoryActor, PublicBuildRevision
from squid.core.builds.models import Build, Door, Entrance
from squid.core.catalogue.domain.titles import CatalogueName
from squid.core.errors import DataIntegrityError
from squid.core.media.application.build_media import PublishedMediaItem
from squid.core.pagination import FIRST_PAGE, Page, PageSelector
from squid.core.permissions.application import PermissionService
from squid.core.permissions.application.ports import PermissionUnitOfWork
from squid.core.permissions.domain import Pattern
from squid.core.permissions.domain.catalogue import (
    BUILD_SUBMISSION_CREATE,
    BUILD_SUBMISSION_EDIT,
    BUILD_SUBMISSION_READ,
    BUILD_SUBMISSION_VIEW_PENDING,
)
from squid.core.schematics.domain.flight import Flight
from squid.core.tags.domain.models import PatternGroup
from squid.core.tags.official import OFFICIAL_TAGS
from squid.core.unit_of_work import ReadUnitOfWork, UnitOfWorkFactory
from squid.core.versions.domain import Edition, ReleaseRange


@dataclass(frozen=True, slots=True)
class CreatorYear:
    year: int
    count: int


COLLABORATORS_SHOWN = 6
"""How many collaborators a creator summary lists."""


@dataclass(frozen=True, slots=True)
class CreatorCollaborator:
    """Someone else credited on a creator's builds.

    `account_id` is the public account the credits belong to, or None for an unlinked name
    or a hidden profile, which appear only by their printed name.
    """

    name: str
    account_id: UUID | None
    shared_builds: int


@dataclass(frozen=True, slots=True)
class CreatorBuilds:
    """The approved builds in a creator's catalogue listing, by year and collaborator."""

    build_ids: tuple[int, ...]
    builds_by_year: tuple[CreatorYear, ...]
    collaborators: tuple[CreatorCollaborator, ...]
    """The people sharing the most builds, most first, then by name."""


class BuildListSort(StrEnum):
    """A named display order for build listings.

    Each order is total, so cursors work with all of them. `ID` lists the newest IDs first and
    never moves a row, which makes it the order for full traversal. `RELEVANCE` puts the best
    matches for the search text first, and is the same as `NEWEST` when there is none.
    `FASTEST_FLIGHT` and `SMALLEST_PINHOLE` count only the movements that the flight and bounds
    listed keep. Builds without the measurement come last.
    """

    ID = "id"
    NEWEST = "newest"
    OLDEST = "oldest"
    UPDATED = "updated"
    FASTEST_OPEN = "fastest_open"
    FASTEST_CLOSE = "fastest_close"
    LONGEST_EXTENSION = "longest_extension"
    FASTEST_EXTENSION = "fastest_extension"
    FASTEST_FLIGHT = "fastest_flight"
    SMALLEST_PINHOLE = "smallest_pinhole"
    FEWEST_PISTONS = "fewest_pistons"
    SMALLEST_VOLUME = "smallest_volume"
    TITLE = "title"
    RELEVANCE = "relevance"


@dataclass(frozen=True, slots=True)
class BuildTagChoice:
    value: str
    name: str
    restriction_type: RestrictionTypeLiteral | None
    builds: int | None = None
    """How many builds would match with this chosen beside the other filters; None when not counted."""
    pattern_group: PatternGroup | None = None


@dataclass(frozen=True, slots=True)
class CreatorChoice:
    value: str
    """The creator name's ID."""
    name: str


@dataclass(frozen=True, slots=True)
class BuildTagChoices:
    """What a build listing could be narrowed to.

    Patterns and restrictions leave out those for other kinds of build, unless a listed build has one anyway.
    `extender_lengths` and `flights` are empty unless the filters name extenders or flying machines.
    """

    patterns: tuple[BuildTagChoice, ...]
    restrictions: tuple[BuildTagChoice, ...]
    tags: tuple[BuildTagChoice, ...]
    creators: tuple[CreatorChoice, ...] = ()
    """The creators the filters name. There are too many to list the rest; see `BuildQueries.creator_choices`."""
    has_creators: bool = False
    """Whether a build the other filters leave credits anyone."""
    door_orientations: tuple[DoorOrientation, ...] = ()
    extender_directions: tuple[ExtenderDirectionLiteral, ...] = ()
    extender_lengths: tuple[int, ...] = ()
    flights: tuple[Flight, ...] = ()
    attachments: tuple[AttachmentKind, ...] = ()
    """Media that some matching build has beside the media already required."""

    def localized(self) -> Self:
        """Name official tags in the reader's language. Shared answers keep the stored names."""
        patterns, restrictions, tags = (
            tuple(replace(choice, name=OFFICIAL_TAGS.label(choice.name)) for choice in choices)
            for choices in (self.patterns, self.restrictions, self.tags)
        )
        return replace(self, patterns=patterns, restrictions=restrictions, tags=tags)


@dataclass(frozen=True, slots=True)
class PublicBuildTag:
    """One allowlisted tag value on a public build summary."""

    key: str
    name: str
    value: Decimal | str | bool | None
    unit: str | None
    edition: Edition | None = None


@dataclass(frozen=True, slots=True)
class PublicBuildDimensions:
    """A three-dimensional measurement in blocks; None means that dimension is unknown."""

    width: int | None
    height: int | None
    depth: int | None


@dataclass(frozen=True, slots=True)
class MeasuredBuild:
    """A build's exact volume in blocks and first timing in game ticks, the measures of a frontier.

    `time` is the opening time of a door or entrance, the retraction time of an extender, and the
    game ticks per block of a flying machine.
    """

    id: int
    name: str
    volume: int
    time: float


@dataclass(frozen=True, slots=True)
class MeasuredBuilds:
    """Builds that compete for records. `unmeasured` counts those without both exact measures."""

    builds: tuple[MeasuredBuild, ...]
    unmeasured: int


@dataclass(frozen=True, slots=True)
class CatalogueBuildRow:
    """The name and size shown before the reader opens a build."""

    id: int
    status: PublicBuildStatus
    catalogue_name: CatalogueName
    given_name: str | None
    ai_generated: bool
    dimensions: PublicBuildDimensions
    holds_record: bool = False

    @classmethod
    def from_build(cls, build: Build) -> CatalogueBuildRow:
        name = build.catalogue_name
        return cls(
            build.id,
            PublicBuildStatus.from_status(build.submission_status),
            name,
            name.distinct(build.display_name),
            bool(build.ai_generated),
            PublicBuildDimensions(build.width, build.height, build.depth),
        )


@dataclass(frozen=True, slots=True)
class PublicBuildCreator:
    name: str
    account_id: UUID | None
    """The public ID of the account credited under this name, if any."""
    no_one: bool = False
    """Whether this credits no one, such as an unknown creator. It has no page to link to."""


@dataclass(frozen=True, slots=True)
class PublicBuildCredit:
    """Public attribution without private account links or provider identifiers."""

    name: str
    kind: CreditKind
    username: str | None
    role: CreditRole
    attribution: CreditAttribution
    account_id: UUID | None
    credit_id: UUID | None = None
    name_id: int | None = None
    display_role: str | None = None


@dataclass(frozen=True, slots=True)
class PublicBuildMention:
    """The linked label, creators and preview for a public build."""

    build_id: int
    catalogue_name: CatalogueName
    given_name: str | None
    creators: tuple[PublicBuildCreator, ...]
    preview: PublicBuildPreview | None
    details_need_verification: bool = False

    @classmethod
    def from_summary(cls, build: PublicBuildSummary) -> PublicBuildMention:
        return cls(
            build.id,
            build.catalogue_name,
            build.given_name,
            build.creators,
            build.preview,
            build.details_need_verification,
        )


@dataclass(frozen=True, slots=True)
class ExpandableSummary:
    """How a listing shows a door that can be built at many openings."""

    width: OpeningAxisRange | None
    height: OpeningAxisRange | None
    depth: OpeningAxisRange | None
    """Each side is null when nobody says how it grows, or when the door's variants differ."""
    variants: int
    volume: str | None
    """The volume formula in blocks, when every variant has the same one."""
    at: DoorAtOpening | None = None
    """The door at the listing's one opening. Set only where a listing asks for one."""
    kind: Literal["expandable"] = "expandable"

    @classmethod
    def from_formulas(cls, formulas: ExpansionFormulas | None) -> Self:
        if formulas is None:
            return cls(None, None, None, 0, None)
        volumes = {variant.volume_formula() for variant in formulas.branches}
        return cls(
            *(OpeningAxisRange.read(formulas, axis) for axis in OPENING_AXES),
            variants=len(formulas.branches),
            volume=volumes.pop() if len(volumes) == 1 else None,
        )


@dataclass(frozen=True, slots=True)
class TileableSummary:
    """How a listing shows a door made of copies of one tile. Everything unknown about the tile is null."""

    width: int | None
    """The part of the doorway one tile covers."""
    height: int | None
    volume: int | None
    """One tile's volume in blocks."""
    volume_approximate: bool
    kind: Literal["tileable"] = "tileable"

    @classmethod
    def from_tile(cls, tile: DoorMeasurements | None) -> Self:
        measured = tile or DoorMeasurements()
        return cls(*measured.door_dimensions[:2], *measured.size.tile_volume)


@dataclass(frozen=True, slots=True)
class PublicBuildSummary:
    """Build fields exposed by public catalogue queries.

    The REST API serializes this type as it is, so every field here is public
    and a new field changes the published contract. When `scaling` is set, the
    dimensions, volume and timings are those of one example of the door.
    """

    id: int
    revision: int
    catalogue_name: CatalogueName
    given_name: str | None
    status: PublicBuildStatus
    category: BuildKind
    dimensions: PublicBuildDimensions
    creators: tuple[PublicBuildCreator, ...]
    tags: tuple[PublicBuildTag, ...]
    preview: PublicBuildPreview | None
    version_spec: VersionSpec
    versions: tuple[str, ...]
    version_ranges: tuple[ReleaseRange, ...]
    """`versions` collapsed into consecutive runs: show these rather than the full list."""
    opening_time: int | None
    closing_time: int | None
    created_at: datetime | None
    updated_at: datetime | None
    details_need_verification: bool = False
    holds_record: bool = False
    """Whether the build holds a record now. Set only where summaries are read with their records."""
    credits: tuple[PublicBuildCredit, ...] = ()
    dimensions_approximate: bool = False
    reported_volume: int | None = None
    reported_volume_approximate: bool = False
    volume: int | None = None
    volume_approximate: bool = False
    volume_conflict: bool = False
    opening_time_approximate: bool = False
    closing_time_approximate: bool = False
    timing_convention: TimingConvention | None = None
    scaling: Annotated[ExpandableSummary | TileableSummary, Field(discriminator="kind")] | None = None
    """What a door of more than one size supports. Null for every other build."""

    def at_opening(self, at: DoorAtOpening | None) -> Self:
        """This summary with an expandable door also measured at a listing's one opening."""
        if at is None or not isinstance(self.scaling, ExpandableSummary):
            return self
        return replace(self, scaling=replace(self.scaling, at=at))

    @classmethod
    def from_build(cls, build: Build, *, include_broader_tags: bool = False) -> PublicBuildSummary:
        """Copy display fields from a persisted build.

        The caller must check visibility first; this method does not require the
        build to be approved.
        """
        # ORM identity columns may still be None before flush.
        if build.id is None:  # pyright: ignore[reportUnnecessaryComparison]
            msg = "persisted build is missing its identifier"
            raise DataIntegrityError(msg)
        versions = tuple(build.versions if build.effective_version_names is None else build.effective_version_names)
        size = build.pictured_size
        entrance = build.pictured if isinstance(build, Entrance) else EntranceSpec()
        volume, approximate = size.volume
        name = build.catalogue_name
        match build.scaling if isinstance(build, Door) else None:
            case ExpandableDoor(formulas=formulas):
                scaling = ExpandableSummary.from_formulas(formulas)
            case TileableDoor(tile=tile):
                scaling = TileableSummary.from_tile(tile)
            case None:
                scaling = None
        return cls(
            id=build.id,
            revision=build.revision,
            catalogue_name=name,
            given_name=name.distinct(build.display_name),
            status=PublicBuildStatus.from_status(build.submission_status),
            details_need_verification=bool(build.ai_generated),
            category=build.category,
            dimensions=PublicBuildDimensions(
                width=size.dimensions[0], height=size.dimensions[1], depth=size.dimensions[2]
            ),
            dimensions_approximate=size.dimensions_approximate,
            reported_volume=size.reported_volume,
            reported_volume_approximate=size.reported_volume_approximate,
            volume=volume,
            volume_approximate=approximate,
            volume_conflict=size.volume_conflict,
            opening_time_approximate=entrance.normal_opening_time_approximate,
            closing_time_approximate=entrance.normal_closing_time_approximate,
            timing_convention=build.timing_convention,
            scaling=scaling,
            creators=tuple(
                dict.fromkeys(
                    PublicBuildCreator(credit.name, credit.account_id, no_one=isinstance(credit.who, NoOne))
                    for credit in build.credits
                    if credit.role in {CreditRole.CREATOR, CreditRole.DESIGNER}
                )
            ),
            credits=tuple(
                PublicBuildCredit(
                    name=credit.name,
                    credit_id=credit.credit_id,
                    name_id=credit.name_id,
                    account_id=credit.account_id,
                    kind=credit.kind,
                    username=credit.who.username if isinstance(credit.who, ProviderIdentity) else None,
                    role=credit.role,
                    attribution=credit.attribution,
                    display_role=credit.display_role,
                )
                for credit in build.credits
            ),
            tags=tuple(
                PublicBuildTag(
                    key=assignment.definition.stable_key,
                    edition=assignment.definition.edition,
                    name=assignment.definition.label,
                    value=assignment.presentation_value,
                    unit=assignment.presentation_unit.key if assignment.presentation_unit else None,
                )
                for assignment in (build.tags if include_broader_tags else build.display_tags)
            ),
            preview=_public_preview(build),
            version_spec=build.version_spec,
            versions=versions,
            version_ranges=build.version_ranges,
            opening_time=entrance.normal_opening_time,
            closing_time=entrance.normal_closing_time,
            created_at=build.submission_time.to_stdlib() if build.submission_time is not None else None,
            updated_at=build.edited_time.to_stdlib() if build.edited_time is not None else None,
        )


@dataclass(frozen=True, slots=True)
class BuildAccess:
    """The facts that decide who may see a build, read without loading it."""

    id: int
    submission_status: BuildStatus
    submitter_account_id: int


@dataclass(frozen=True, slots=True)
class ListedBuild:
    """A build summary with the private facts that decide who may see and edit it."""

    summary: PublicBuildSummary
    submission_status: BuildStatus
    submitter_account_id: int
    maintainer_account_ids: frozenset[int]
    """The submitter and accounts linked to `creator` credits, as `Build.maintainer_account_ids`."""

    @property
    def id(self) -> int:
        return self.summary.id

    def edit_access(self, account_id: int | None, *, may_edit_any: bool) -> EditAccess:
        return EditAccess.of(self.maintainer_account_ids, account_id, may_edit_any=may_edit_any)


def _public_preview(build: Build) -> PublicBuildPreview | None:
    return PublishedMediaItem.select_preview(
        PublishedMediaItem.linked(build),
        retained=build.retained_preview if build.submission_status is BuildStatus.APPROVED else None,
    )


@dataclass(frozen=True, slots=True)
class MeasurementChange:
    label: str
    unit: str
    before: int | None
    after: int | None


_BUILD_MEASUREMENTS = ("width", "height", "depth", "reported_volume")
_ENTRANCE_MEASUREMENTS = ("door_width", "door_height", "door_depth", *ENTRANCE_TIMINGS)
_EXTENDER_MEASUREMENTS = ("extension_length", *EXTENDER_TIMINGS)


def measurement_fields(category: BuildKind) -> tuple[str, ...]:
    if category in (BuildKind.DOOR, BuildKind.ENTRANCE):
        return _BUILD_MEASUREMENTS + _ENTRANCE_MEASUREMENTS
    if category is BuildKind.EXTENDER:
        return _BUILD_MEASUREMENTS + _EXTENDER_MEASUREMENTS
    return _BUILD_MEASUREMENTS


def iteration_measurements(category: BuildKind, fields: Mapping[str, int | None]) -> dict[tuple[str, str], int | None]:
    values = {}
    for field_name in measurement_fields(category):
        label = field_name.replace("door_", "opening ").removeprefix("normal_").replace("_", " ").capitalize()
        unit = "game ticks" if field_name.endswith("_time") else "blocks"
        values[label, unit] = fields[field_name]
    return values


class BuildReader(Protocol):
    async def get(self, build_id: int, *, approved_only: bool = False) -> Build | None: ...

    async def get_many(self, build_ids: Sequence[int]) -> list[Build]: ...


class BuildQueries(Protocol):
    """Build persistence queries required by search workflows."""

    async def pick(self, query: str, day: str | None) -> int | None: ...

    async def similar(self, source: Build) -> Sequence[PublicBuildSummary]: ...

    async def measured(self, filters: BuildListFilters) -> MeasuredBuilds: ...

    async def approved_measurements(self, build_id: int) -> dict[tuple[str, str], int | None] | None: ...

    async def approved_successors(self, build_id: int) -> Sequence[int]: ...

    async def creator_builds(self, filters: BuildListFilters) -> CreatorBuilds: ...

    async def get_summaries(self, build_ids: Sequence[int]) -> Sequence[ListedBuild]: ...

    async def get_access(self, build_ids: Sequence[int]) -> Sequence[BuildAccess]: ...

    async def get_public_mentions(self, build_ids: Sequence[int]) -> Sequence[PublicBuildMention]: ...

    async def get_public_summaries(self, build_ids: Sequence[int]) -> Sequence[PublicBuildSummary]: ...

    async def list_page(
        self,
        *,
        statuses: frozenset[BuildStatus],
        filters: BuildListFilters,
        submitter_account_id: int | None,
        sort: BuildListSort,
        selector: PageSelector,
        page_size: int,
    ) -> Page[Build]: ...

    async def list_summaries(
        self,
        *,
        statuses: frozenset[BuildStatus],
        filters: BuildListFilters,
        submitter_account_id: int | None,
        sort: BuildListSort,
        selector: PageSelector,
        page_size: int,
    ) -> Page[PublicBuildSummary]: ...

    async def list_catalogue_rows(
        self,
        *,
        statuses: frozenset[BuildStatus],
        filters: BuildListFilters,
        sort: BuildListSort,
        selector: PageSelector,
        page_size: int,
    ) -> Page[CatalogueBuildRow]: ...

    async def count(
        self,
        *,
        statuses: frozenset[BuildStatus],
        filters: BuildListFilters,
        submitter_account_id: int | None,
    ) -> int: ...

    async def tag_choices(
        self, statuses: frozenset[BuildStatus], submitter_account_id: int | None, filters: BuildListFilters
    ) -> BuildTagChoices: ...

    async def opening_choices(self, filters: BuildListFilters) -> tuple[OpeningChoice, ...]: ...

    async def creator_choices(self, filters: BuildListFilters) -> tuple[CreatorChoice, ...]: ...


class SemanticBuildSearch(Protocol):
    """Natural-language build lookup."""

    async def find_build_id(self, query: str) -> int | None: ...


def private_build_submitter(actor: Actor, *, editing: bool = False) -> int | None:
    """Return the submitter whose private builds the credential can access by ownership."""
    owner_id = actor.linked_account_id
    if owner_id is not None and actor.credential_limit is not None:
        owner_nodes = (BUILD_SUBMISSION_READ, BUILD_SUBMISSION_CREATE) if editing else (BUILD_SUBMISSION_READ,)
        if not any(Pattern.parse(raw).matches(node) for raw in actor.credential_limit for node in owner_nodes):
            owner_id = None
    return owner_id


async def visible_builds[B: Build | BuildAccess | ListedBuild](
    builds: Sequence[B],
    actor: Actor,
    permissions: PermissionService | None,
    *,
    editing: bool = False,
    uow: PermissionUnitOfWork | None = None,
) -> Sequence[B]:
    """Include private builds for the submitter, permitted staff, and background processors."""
    if isinstance(actor, WorkerActor):
        return builds
    owner_id = private_build_submitter(actor, editing=editing)
    visible = [
        build
        for build in builds
        if build.submission_status is BuildStatus.APPROVED
        or (owner_id is not None and build.submitter_account_id == owner_id)
    ]
    if len(visible) == len(builds) or permissions is None:
        return visible
    nodes = (BUILD_SUBMISSION_VIEW_PENDING, BUILD_SUBMISSION_EDIT) if editing else (BUILD_SUBMISSION_VIEW_PENDING,)
    if (await permissions.check(actor, *nodes, mode="any", uow=uow)).allowed:
        return builds
    return visible


class BuildChoiceCache:
    """Filter choices for the public catalogue. Reading ones older than five minutes refreshes them."""

    def __init__(self, sharing: AnswerSharing) -> None:
        self.tags = AnswerCache("build-choices", TypeAdapter(BuildTagChoices), sharing)
        self.openings = AnswerCache("build-openings", TypeAdapter(tuple[OpeningChoice, ...]), sharing)
        self.creators = AnswerCache("build-creators", TypeAdapter(tuple[CreatorChoice, ...]), sharing)


class BuildQueryService:
    """Read stored builds by ID, listing filters, or a natural-language query."""

    def __init__(
        self,
        semantic_search: SemanticBuildSearch,
        permissions: PermissionService,
        *,
        uow_factory: UnitOfWorkFactory[BuildQueryUnitOfWork],
        actor: Actor,
        choices: BuildChoiceCache | None = None,
    ):
        self._actor = actor
        self._uow_factory = uow_factory
        self._semantic_search = semantic_search
        self._choices = choices or BuildChoiceCache(AnswerSharing())
        self._permissions = permissions

    async def get(self, build_id: int) -> Build | None:
        rows = await self.get_many((build_id,))
        return rows[0] if rows else None

    async def require_public(self, build_id: int) -> None:
        """Raise BuildNotFoundError unless the build is approved, as `get_public` would, without loading it."""
        async with self._uow_factory() as uow:
            access = await uow.build_queries.get_access((build_id,))
        if not access or access[0].submission_status is not BuildStatus.APPROVED:
            raise BuildNotFoundError(build_id)

    async def get_access(self, build_id: int) -> BuildAccess | None:
        """Return a build's visibility facts if `get` would find it, without loading the build."""
        async with self._uow_factory() as uow:
            access = await uow.build_queries.get_access((build_id,))
        visible = await visible_builds(access, self._actor, self._permissions)
        return visible[0] if visible else None

    async def get_public(self, build_id: int) -> Build:
        """Return a approved build, or raise BuildNotFoundError.

        Missing, pending, and denied builds produce the same error so this public
        lookup does not reveal builds awaiting review.
        """
        async with self._uow_factory() as uow:
            build = await uow.builds.get(build_id, approved_only=True)
            if build is None:
                raise BuildNotFoundError(build_id)
            return build

    async def check_opening(self, build_id: int, opening: Opening | None) -> OpeningCheck:
        """Measure an approved expandable door at `opening`, or without one, at the opening its page starts from.

        A door without formulas, or of another kind, supports no opening Squid can calculate.
        """
        build = await self.get_public(build_id)
        formulas = build.formulas if isinstance(build, Door) else None
        if formulas is None:
            return OpeningCheck(opening)
        assert isinstance(build, Door)
        return OpeningCheck.of(formulas, opening, example=build.pictured.opening)

    async def iterations(self, build: Build) -> tuple[tuple[int, ...], tuple[MeasurementChange, ...]]:
        async with self._uow_factory() as uow:
            successors = tuple(await uow.build_queries.approved_successors(build.id))
            before = (
                await uow.build_queries.approved_measurements(build.predecessor_id) if build.predecessor_id else None
            )
        if before is None:
            return successors, ()
        after = iteration_measurements(
            build.category, {name: getattr(build, name) for name in measurement_fields(build.category)}
        )
        return successors, tuple(
            MeasurementChange(label, unit, before.get((label, unit)), value)
            for (label, unit), value in after.items()
            if before.get((label, unit)) != value
        )

    async def publication(self, build: Build) -> BuildPublication:
        async with self._uow_factory() as uow:
            return await uow.build_history.publication(build)

    async def submitters(self, build_ids: Sequence[int]) -> dict[int, HistoryActor]:
        """Map build IDs to their submitters' public names; the caller must already see the builds."""
        async with self._uow_factory() as uow:
            return await uow.build_history.submitters(build_ids)

    async def public_history(
        self, build_id: int, labels: Mapping[str, str], *, selector: PageSelector, page_size: int
    ) -> Page[PublicBuildRevision]:
        async with self._uow_factory() as uow:
            access = await uow.build_queries.get_access((build_id,))
            if not access or access[0].submission_status is not BuildStatus.APPROVED:
                raise BuildNotFoundError(build_id)
            return await uow.build_history.public_page(build_id, labels, selector=selector, page_size=page_size)

    async def get_many(self, build_ids: Sequence[int]) -> list[Build]:
        """Load builds in the caller's requested order, omitting missing rows."""
        async with self._uow_factory() as uow:
            rows = await uow.builds.get_many(build_ids)
        return list(await visible_builds(rows, self._actor, self._permissions))

    async def get_summaries(self, build_ids: Sequence[int]) -> list[PublicBuildSummary]:
        """Summarize the builds the caller may see, in requested order, without loading whole builds."""
        async with self._uow_factory() as uow:
            rows = await uow.build_queries.get_summaries(build_ids)
            summaries = await self._with_holding(uow, [row.summary for row in rows])
        visible = {row.id for row in await visible_builds(rows, self._actor, self._permissions)}
        return [summary for summary in summaries if summary.id in visible]

    async def get_public_mentions(self, build_ids: Sequence[int]) -> Sequence[PublicBuildMention]:
        async with self._uow_factory() as uow:
            return await uow.build_queries.get_public_mentions(build_ids)

    async def get_public_summaries(
        self, build_ids: Sequence[int], *, include_holding: bool = True
    ) -> Sequence[PublicBuildSummary]:
        """Return approved summaries in requested order, optionally with whether each holds a record."""
        async with self._uow_factory() as uow:
            summaries = await uow.build_queries.get_public_summaries(build_ids)
            return await self._with_holding(uow, summaries) if include_holding else summaries

    async def pick(self, *, query: str = "", daily: bool = False) -> int | None:
        """Choose among approved matches. Daily picks use a shared UTC date."""
        day = datetime.now(UTC).date().isoformat() if daily else None
        async with self._uow_factory() as uow:
            return await uow.build_queries.pick(query, day)

    async def similar(self, build_id: int) -> Sequence[PublicBuildSummary]:
        async with self._uow_factory() as uow:
            source = await uow.builds.get(build_id, approved_only=True)
            if source is None:
                raise BuildNotFoundError(build_id)
            return await uow.build_queries.similar(source)

    async def measured(self, filters: BuildListFilters) -> MeasuredBuilds:
        """Return the approved builds matching `filters` that may hold records, by volume and time."""
        async with self._uow_factory() as uow:
            return await uow.build_queries.measured(filters)

    async def get_public_summary(self, build_id: int) -> PublicBuildSummary:
        """Return an approved build's summary, or raise BuildNotFoundError as `get_public` does."""
        summaries = await self.get_public_summaries((build_id,))
        if not summaries:
            raise BuildNotFoundError(build_id)
        return summaries[0]

    async def compare(self, build_id: int, other_id: int) -> tuple[PublicBuildSummary, PublicBuildSummary]:
        """Return the two approved builds in link order."""
        builds = {
            build.id: build for build in await self.get_public_summaries((build_id, other_id), include_holding=False)
        }
        for identifier in (build_id, other_id):
            if identifier not in builds:
                raise BuildNotFoundError(identifier)
        return builds[build_id], builds[other_id]

    async def list_page(
        self,
        *,
        statuses: frozenset[BuildStatus],
        filters: BuildListFilters = EMPTY_BUILD_FILTERS,
        submitter_account_id: int | None = None,
        sort: BuildListSort = BuildListSort.ID,
        selector: PageSelector = FIRST_PAGE,
        page_size: int = 20,
    ) -> Page[Build]:
        """Return a page of whole builds filtered by the supplied statuses and optional submitter.

        Unpublished listings require review access unless restricted to the caller's own submissions.
        Use `list_summaries` unless the caller needs the builds themselves.
        """
        await self._require_listing(statuses, submitter_account_id)
        async with self._uow_factory() as uow:
            return await uow.build_queries.list_page(
                statuses=statuses,
                filters=filters,
                submitter_account_id=submitter_account_id,
                sort=sort,
                selector=selector,
                page_size=page_size,
            )

    async def list_summaries(
        self,
        *,
        statuses: frozenset[BuildStatus],
        filters: BuildListFilters = EMPTY_BUILD_FILTERS,
        submitter_account_id: int | None = None,
        sort: BuildListSort = BuildListSort.ID,
        selector: PageSelector = FIRST_PAGE,
        page_size: int = 20,
    ) -> Page[PublicBuildSummary]:
        """Return the page `list_page` would, as summaries."""
        await self._require_listing(statuses, submitter_account_id)
        async with self._uow_factory() as uow:
            page = await uow.build_queries.list_summaries(
                statuses=statuses,
                filters=filters,
                submitter_account_id=submitter_account_id,
                sort=sort,
                selector=selector,
                page_size=page_size,
            )
            return page.with_items(await self._with_holding(uow, page.items))

    async def list_catalogue_rows(
        self,
        *,
        statuses: frozenset[BuildStatus],
        filters: BuildListFilters = EMPTY_BUILD_FILTERS,
        sort: BuildListSort = BuildListSort.ID,
        selector: PageSelector = FIRST_PAGE,
        page_size: int = 20,
    ) -> Page[CatalogueBuildRow]:
        """List names, dimensions and record holding of the builds `list_summaries` would list."""
        await self._require_listing(statuses, None)
        async with self._uow_factory() as uow:
            page = await uow.build_queries.list_catalogue_rows(
                statuses=statuses, filters=filters, sort=sort, selector=selector, page_size=page_size
            )
            holders = await uow.record_queries.record_holders([row.id for row in page.items])
        return page.with_items(replace(row, holds_record=row.id in holders) for row in page.items)

    @staticmethod
    async def _with_holding(
        uow: BuildQueryUnitOfWork, summaries: Sequence[PublicBuildSummary]
    ) -> list[PublicBuildSummary]:
        holders = await uow.record_queries.record_holders([summary.id for summary in summaries])
        return [replace(summary, holds_record=summary.id in holders) for summary in summaries]

    async def _require_listing(self, statuses: frozenset[BuildStatus], submitter_account_id: int | None) -> None:
        actor = self._actor
        own_submissions = actor.linked_account_id is not None and submitter_account_id == actor.linked_account_id
        if statuses != frozenset({BuildStatus.APPROVED}) and not isinstance(actor, WorkerActor) and not own_submissions:
            await self._permissions.require(actor, BUILD_SUBMISSION_VIEW_PENDING)

    async def tag_choices(
        self, statuses: frozenset[BuildStatus], submitter_account_id: int | None, filters: BuildListFilters
    ) -> BuildTagChoices:
        await self._require_listing(statuses, submitter_account_id)

        async def load() -> BuildTagChoices:
            async with self._uow_factory() as uow:
                return await uow.build_queries.tag_choices(statuses, submitter_account_id, filters)

        # Only the public catalogue's choices are shared between visitors.
        if filters.query or submitter_account_id is not None or statuses != frozenset({BuildStatus.APPROVED}):
            return (await load()).localized()
        return (await self._choices.tags.get(filters, load)).localized()

    async def opening_choices(self, filters: BuildListFilters = EMPTY_BUILD_FILTERS) -> tuple[OpeningChoice, ...]:
        """Suggest door openings for the approved builds `filters` lists, with each one's build count."""

        async def load() -> tuple[OpeningChoice, ...]:
            async with self._uow_factory() as uow:
                return await uow.build_queries.opening_choices(filters)

        return await (load() if filters.query else self._choices.openings.get(filters, load))

    async def creator_choices(self, filters: BuildListFilters = EMPTY_BUILD_FILTERS) -> tuple[CreatorChoice, ...]:
        """List the creators credited on the approved builds `filters` lists, whichever creators it names."""
        filters = replace(filters, creator_name_ids=(), creator_match=SetMatchMode.ANY, unattributed=False)

        async def load() -> tuple[CreatorChoice, ...]:
            async with self._uow_factory() as uow:
                return await uow.build_queries.creator_choices(filters)

        return await (load() if filters.query else self._choices.creators.get(filters, load))

    async def semantic(self, query: str) -> Build | None:
        """Return the nearest indexed build, or None if no match can be loaded."""
        build_id = await self._semantic_search.find_build_id(query)
        if build_id is None:
            return None
        return await self.get(build_id)


class PublicHistoryReader(Protocol):
    async def publication(self, build: Build) -> BuildPublication: ...

    async def submitters(self, build_ids: Sequence[int]) -> dict[int, HistoryActor]: ...

    async def public_page(
        self, build_id: int, labels: Mapping[str, str], *, selector: PageSelector, page_size: int
    ) -> Page[PublicBuildRevision]: ...


class RecordHolders(Protocol):
    async def record_holders(self, build_ids: Collection[int]) -> Collection[int]:
        """Return the approved builds among `build_ids` that hold a record now."""
        ...


class BuildQueryUnitOfWork(ReadUnitOfWork, Protocol):
    @property
    def build_history(self) -> PublicHistoryReader: ...

    @property
    def record_queries(self) -> RecordHolders: ...

    @property
    def builds(self) -> BuildReader: ...

    @property
    def build_queries(self) -> BuildQueries: ...
