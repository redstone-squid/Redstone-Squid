"""Public build representations."""

from dataclasses import dataclass, fields, replace
from datetime import datetime
from enum import StrEnum
from typing import Annotated, Literal, Self, cast
from uuid import UUID

from litestar.di import NamedDependency
from litestar.openapi.spec import Example
from litestar.params import QueryParameter, SkipValidation
from pydantic import AnyHttpUrl, BaseModel, ConfigDict, Field

from squid.api.v1.schemas.schematics import SchematicSummary
from squid.api.v1.schemas.submission_media import DraftMediaArtifactRole, DraftMediaResponse, DraftMediaStatus
from squid.core.auth.application.viewer import ViewerBallot
from squid.core.builds.application.edit_schema import BuildChanges as BuildChanges
from squid.core.builds.application.queries import (
    MeasurementChange,
    PublicBuildDimensions,
    PublicBuildSummary,
)
from squid.core.builds.domain import BuildStatus, DoorOpeningFilter, StoredDoorOrientation
from squid.core.builds.domain.compatibility import CompatibilityRun
from squid.core.builds.domain.door_form import DoorForm, ExpandableDoor, FixedDoor, TileableDoor
from squid.core.builds.domain.edit_policy import BuildEditMode
from squid.core.builds.domain.expansion import ExpansionFormulas
from squid.core.builds.domain.expansion_evaluation import ExpansionReview, PointStatus
from squid.core.builds.domain.measurements import DoorMeasurements, EntranceSpec
from squid.core.builds.history import BuildLastEdit, HistoryActor
from squid.core.builds.models import Build, Door, Entrance, Extender, FlyingMachine
from squid.core.media.application.build_media import PublishedMediaItem
from squid.core.records.domain.categories import CategorySearch
from squid.core.records.domain.holdings import BuildHoldings, MultiSizeHolding, RestrictionGroup
from squid.core.schematics.domain.doors.detection import DoorCycle
from squid.core.schematics.domain.flight import FlightDirection, FlightStart
from squid.core.tags.domain.models import TagLink


class BuildStatusFilter(StrEnum):
    """Moderation state selectable on the authoritative build collection."""

    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"

    def to_domain(self) -> BuildStatus:
        return BuildStatus[self.name]


def door_opening_filter(
    opening: Annotated[
        str | None,
        QueryParameter(
            description=(
                "Door openings as an expression, such as 3x3, 3+x3+, nx(n+1) or wide, with any limits "
                "after commas, as in nxn, n>=3. Skydoors and trapdoors also match the opening flipped. "
                "An exact opening with its depth, such as 3x3x1, also matches door families that build it."
            ),
            examples=[Example(value="3x3"), Example(value="nx(n+1), n>=3")],
        ),
    ] = None,
) -> DoorOpeningFilter:
    """Read the opening expression shared by doors and entrances."""
    return DoorOpeningFilter.parse(opening or "")


DoorOpening = NamedDependency[SkipValidation[DoorOpeningFilter]]
"""The door opening filter `door_opening_filter` reads from the query."""


class BuildLinks(BaseModel):
    """Allowlisted public media links attached to a build."""

    model_config = ConfigDict(extra="forbid")

    world_downloads: list[str]
    schematics: list[str]


class CatalogueEntry(BaseModel):
    """The same build in another site's catalogue."""

    model_config = ConfigDict(from_attributes=True)

    catalogue: str
    label: str
    """The catalogue's name, such as `Flying Machine DB`."""
    reference: str
    """The build's ID there, such as `FM-2005`."""
    url: str


class BuildSchematicOverview(BaseModel):
    count: int
    primary: SchematicSummary | None
    door_cycle: DoorCycle | None = None
    """The door's simulated timing, from a file that only reviewers may see if the viewer is one."""
    timing_disputed: bool = False
    """Whether the simulated timing differs from the build's exact opening or closing time."""
    starts: tuple[FlightStart, ...] = ()
    """How to start a flying machine, from the same file as `door_cycle`."""


class BuildMedia(BaseModel):
    upload_id: UUID | None = None
    kind: Literal["image", "video", "render"]
    url: str
    thumbnail_url: str | None = None
    medium_url: str | None = None
    width: int | None = None
    height: int | None = None
    alt: str | None = None
    content_type: str | None = None
    """The file's media type for uploads served by the API; null for linked media."""
    embed_url: str | None = None
    """A player URL for a linked video from a host pages may frame, currently YouTube or Bilibili."""

    @classmethod
    def from_item(cls, item: PublishedMediaItem) -> Self:
        return cls(
            upload_id=item.upload_id,
            kind=item.kind,
            url=item.url,
            thumbnail_url=item.thumbnail_url,
            medium_url=item.medium_url,
            width=item.width,
            height=item.height,
            alt=item.title,
            content_type=item.content_type,
            embed_url=item.embed_url,
        )

    @classmethod
    def from_draft(cls, media: DraftMediaResponse) -> Self | None:
        """A draft's upload as its build will show it, or None until it is processed."""
        artifacts = {artifact.role: artifact for artifact in media.artifacts}
        output = artifacts.get(DraftMediaArtifactRole.OUTPUT)
        if media.status is not DraftMediaStatus.COMPLETED or output is None:
            return None
        thumbnail = artifacts.get(DraftMediaArtifactRole.VIDEO_THUMBNAIL)
        return cls(
            upload_id=media.id,
            kind=media.kind.value,
            url=output.url,
            thumbnail_url=thumbnail.url if thumbnail is not None else None,
            width=output.width,
            height=output.height,
            content_type=output.content_type,
        )


class BuildSponsor(BaseModel):
    """Public sponsor details captured when the build was finalized."""

    model_config = ConfigDict(extra="forbid")

    installation_id: UUID
    display_name: str | None
    address: str | None
    description: str | None
    website_url: AnyHttpUrl | None


class _EntranceMeasurements(BaseModel):
    """Opening dimensions and additional entrance timings in game ticks."""

    model_config = ConfigDict(extra="forbid")

    door_dimensions: PublicBuildDimensions
    visible_opening_time: int | None
    visible_closing_time: int | None
    opening_reset_time: int | None = None
    closing_reset_time: int | None = None
    visible_opening_time_approximate: bool = False
    visible_closing_time_approximate: bool = False
    opening_reset_time_approximate: bool = False
    closing_reset_time_approximate: bool = False

    @classmethod
    def from_build(cls, build: Entrance) -> _EntranceMeasurements:
        return cls.from_measurements(build.pictured)

    @classmethod
    def from_measurements(cls, entrance: EntranceSpec) -> Self:
        width, height, depth = entrance.door_dimensions
        return cls(
            door_dimensions=PublicBuildDimensions(width=width, height=height, depth=depth),
            visible_opening_time=entrance.visible_opening_time,
            visible_closing_time=entrance.visible_closing_time,
            opening_reset_time=entrance.opening_reset_time,
            closing_reset_time=entrance.closing_reset_time,
            visible_opening_time_approximate=entrance.visible_opening_time_approximate,
            visible_closing_time_approximate=entrance.visible_closing_time_approximate,
            opening_reset_time_approximate=entrance.opening_reset_time_approximate,
            closing_reset_time_approximate=entrance.closing_reset_time_approximate,
        )


class EntranceDetails(_EntranceMeasurements):
    category: Literal["entrance"] = "entrance"


class FixedForm(BaseModel):
    """The door is one size, and the build's measurements are its own."""

    kind: Literal["fixed"] = "fixed"


class ExpandableForm(BaseModel):
    """The door can be built at many sizes, and the build's measurements are those of one example."""

    kind: Literal["expandable"] = "expandable"
    formulas: ExpansionFormulas | None
    """Null when nobody has said how the door expands."""


class DoorTile(_EntranceMeasurements):
    """One tile's opening, outer size and timings."""

    opening_time: int | None
    closing_time: int | None
    opening_time_approximate: bool
    closing_time_approximate: bool
    dimensions: PublicBuildDimensions
    volume: int | None
    volume_approximate: bool

    @classmethod
    def from_tile(cls, tile: DoorMeasurements) -> Self:
        width, height, depth = tile.size.dimensions
        volume, approximate = tile.size.tile_volume
        return cls(
            **_EntranceMeasurements.from_measurements(tile).model_dump(),
            opening_time=tile.normal_opening_time,
            closing_time=tile.normal_closing_time,
            opening_time_approximate=tile.normal_opening_time_approximate,
            closing_time_approximate=tile.normal_closing_time_approximate,
            dimensions=PublicBuildDimensions(width=width, height=height, depth=depth),
            volume=volume,
            volume_approximate=approximate,
        )


class TileableForm(BaseModel):
    """The door is copies of one tile, and the build's measurements are those of one example."""

    kind: Literal["tileable"] = "tileable"
    tile: DoorTile | None
    """Null until someone measures one tile."""


type DoorFormDetails = Annotated[FixedForm | ExpandableForm | TileableForm, Field(discriminator="kind")]


class DoorDetails(_EntranceMeasurements):
    """Facts owned by doors. `form` says whether the measurements are the door's own or an example's."""

    category: Literal["door"] = "door"
    form: DoorFormDetails
    orientation: StoredDoorOrientation
    patterns: list[str]


class ExtenderDetails(BaseModel):
    """Facts owned by piston extenders. Timings are in game ticks."""

    model_config = ConfigDict(extra="forbid")

    category: Literal["extender"] = "extender"
    orientation: str | None
    patterns: list[str]
    extension_length: int | None
    extender_type: str | None
    extension_time: int | None
    retraction_time: int | None
    extension_reset_time: int | None
    retraction_reset_time: int | None
    extension_time_approximate: bool = False
    retraction_time_approximate: bool = False
    extension_reset_time_approximate: bool = False
    retraction_reset_time_approximate: bool = False


class GeneralDetails(BaseModel):
    """The categories that add no facts beyond the shared ones."""

    model_config = ConfigDict(extra="forbid")

    category: Literal["utility", "other"]


class MovementModeDetails(BaseModel):
    """A movement that a flying machine can repeat."""

    model_config = ConfigDict(extra="forbid")

    displacement: tuple[int, int, int]
    """Blocks moved each cycle along X, Y and Z."""
    direction: FlightDirection
    cycle_time: int
    """Game ticks between repeats."""
    speed: float
    """Blocks per second. Diagonal movement counts the blocks along each axis."""
    push_limit: int | None
    pinhole_size: int | None
    """How many cells of a wall across its path must be open for the machine to fit through."""


class FlyingMachineDetails(BaseModel):
    model_config = ConfigDict(extra="forbid")

    category: Literal["flying_machine"] = "flying_machine"
    modes: list[MovementModeDetails]
    """Fastest first."""
    piston_count: int | None
    """Normal and sticky pistons, counted in the schematic."""


type OpeningAxisSample = Annotated[int, Field(ge=1, le=2**31 - 1)] | None


class DoorExpansionReviewRequest(BaseModel):
    """Expansion facts to check, and the opening measured in the schematic."""

    model_config = ConfigDict(extra="forbid")

    expansion: ExpansionFormulas
    opening: tuple[OpeningAxisSample, OpeningAxisSample, OpeningAxisSample] = (None, None, None)
    """Width, height and depth; null for a size not measured yet. A null depth means one block."""


class ExpansionDiagnosticResponse(BaseModel):
    """A field Squid can't calculate with, such as `branches[0].volume`."""

    path: str
    code: Literal[
        "missing",
        "unsupported",
        "ambiguous_mapping",
        "invalid_value",
        "volume_conflict",
        "duplicate",
        "incomplete_domain",
    ]


class DoorExpansionReview(BaseModel):
    """What the facts mean: the title they give, whether they cover the schematic, and problems.

    `sample` is supported when a variant covers the measured opening, outside_domain when none
    does, unresolved when the facts don't settle it, unmapped when no variant states its opening,
    and null until the opening's width and height are known. Problems don't block submission;
    the fields they name are kept as written but don't count toward records.
    """

    title: str
    sample: PointStatus | None
    diagnostics: list[ExpansionDiagnosticResponse]

    @classmethod
    def from_review(cls, review: ExpansionReview) -> Self:
        return cls(
            title=review.title,
            sample=review.sample,
            diagnostics=[
                ExpansionDiagnosticResponse.model_validate({"path": issue.path, "code": issue.code})
                for issue in review.diagnostics
            ],
        )


type BuildDetails = Annotated[
    DoorDetails | EntranceDetails | ExtenderDetails | FlyingMachineDetails | GeneralDetails,
    Field(discriminator="category"),
]


def _door_form(form: DoorForm) -> DoorFormDetails:
    match form:
        case FixedDoor():
            return FixedForm()
        case TileableDoor(tile=tile):
            return TileableForm(tile=DoorTile.from_tile(tile) if tile is not None else None)
        case ExpandableDoor(formulas=formulas):
            if formulas is not None:
                variants = tuple(
                    variant.model_copy(update={"build_dimensions": variant.reported_build_dimensions()})
                    for variant in formulas.branches
                )
                formulas = formulas.model_copy(update={"variants": variants})
            return ExpandableForm(formulas=formulas)


def _details(build: Build) -> BuildDetails:
    """Project the category-specific facts, keyed by the build's own category."""
    match build:
        case Door():
            return DoorDetails(
                form=_door_form(build.form),
                orientation=build.orientation,
                patterns=list(build.patterns),
                **_EntranceMeasurements.from_build(build).model_dump(),
            )
        case Entrance():
            return EntranceDetails(**_EntranceMeasurements.from_build(build).model_dump())
        case Extender():
            return ExtenderDetails(
                orientation=build.orientation,
                patterns=list(build.patterns),
                extension_length=build.extension_length,
                extender_type=build.extender_type,
                extension_time=build.extension_time,
                retraction_time=build.retraction_time,
                extension_reset_time=build.extension_reset_time,
                retraction_reset_time=build.retraction_reset_time,
                extension_time_approximate=build.extension_time_approximate,
                retraction_time_approximate=build.retraction_time_approximate,
                extension_reset_time_approximate=build.extension_reset_time_approximate,
                retraction_reset_time_approximate=build.retraction_reset_time_approximate,
            )
        case FlyingMachine():
            return FlyingMachineDetails(
                piston_count=build.piston_count,
                modes=[
                    MovementModeDetails(
                        displacement=mode.displacement,
                        direction=mode.direction,
                        cycle_time=mode.cycle_time,
                        speed=mode.speed,
                        push_limit=mode.push_limit,
                        pinhole_size=mode.pinhole_size,
                    )
                    for mode in build.modes
                ],
            )
        case _:
            return GeneralDetails(category=cast(Literal["utility", "other"], build.category.value))


@dataclass(frozen=True, slots=True)
class BuildViewer:
    edit_mode: BuildEditMode
    can_edit: bool
    can_change_category: bool
    can_merge: bool
    take_down_reasons: list[str]
    """The reason codes the viewer may take the build down for; empty when they may not."""
    can_review: bool
    can_download_private_schematics: bool
    can_measure_timing: bool
    followed_account_subscription_ids: dict[UUID, int]
    ballot: ViewerBallot | None


class CompatibilityReportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: str = Field(min_length=1, max_length=80)
    compatible: bool


class CompatibilityReportResult(BaseModel):
    counted: bool
    """False while the result waits for a maintainer or moderator to confirm it."""


class PendingVersionResultsView(BaseModel):
    """Members' unconfirmed results for one release. They do not change the build's releases."""

    model_config = ConfigDict(from_attributes=True)

    build_id: int
    version: str
    works: int
    fails: int


class VersionResults(BaseModel):
    pending: list[PendingVersionResultsView]
    can_decide: bool
    """Whether the caller maintains or moderates the build, so may confirm or reject results."""


class VersionResultDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: str = Field(min_length=1, max_length=80)
    compatible: bool | None
    """Confirm the results that agree with this, rejecting the rest. None rejects them all."""


@dataclass(frozen=True, slots=True, kw_only=True)
class BuildDetail(PublicBuildSummary):
    """A build summary with category-specific details, restrictions, and media links.

    Read details.category to determine which fields are available. For example,
    a door has door_dimensions; utility builds have no category-specific fields.
    """

    details: BuildDetails
    restrictions: dict[str, list[str]]
    tag_links: tuple[TagLink, ...] = ()
    unofficial_tags: tuple[str, ...] = ()
    """Restriction, pattern and tag names on the build that match no official tag yet."""
    description: str | None
    completed: str | None = None
    """When the creators finished the build: a year, month or day such as `2019-03`, or older free text."""
    completion_evidence: str | None = None
    """How anyone knows when the build was finished."""
    links: BuildLinks
    catalogue_entries: tuple[CatalogueEntry, ...] = ()
    media: list[BuildMedia]
    original_message_url: str | None = None
    """The Discord message the build was submitted from, when it was posted in a server."""
    approved_at: datetime | None = None
    submitted_by: HistoryActor | None = None
    last_edited: BuildLastEdit | None = None
    history_count: int = 0
    vote_session_id: int | None = None
    records: tuple[RestrictionGroup, ...] = ()
    """The records the build holds or held, grouped by what they are without restrictions. Records a listed one implies are left out."""
    multi_size_records: tuple[MultiSizeHolding, ...] = ()
    """The sizes the build wins in records that cover many. `records` leaves out single sizes these include."""
    record_categories: tuple[CategorySearch, ...] = ()
    """The record category the build competes in with all its restrictions, per edition."""
    submitted_at: datetime | None
    schematics: BuildSchematicOverview | None = None
    viewer: BuildViewer | None = None
    sponsor: BuildSponsor | None = None
    predecessor_id: int | None = None
    iteration_note: str | None = None
    successor_ids: tuple[int, ...] = ()
    measurement_changes: tuple[MeasurementChange, ...] = ()
    compatibility_evidence: tuple[CompatibilityRun, ...] = ()

    @classmethod
    def from_domain(cls, build: Build, titles: BuildHoldings, /) -> Self:
        """Render public detail without raw extra_info or account identifiers."""
        summary = replace(
            PublicBuildSummary.from_build(build),
            holds_record=bool(titles.held or titles.multi_size),
        )
        return cls(
            **{field.name: getattr(summary, field.name) for field in fields(summary)},
            predecessor_id=build.predecessor_id,
            iteration_note=build.iteration_note,
            details=_details(build),
            compatibility_evidence=CompatibilityRun.group(build.compatibility_evidence, build.release_catalogue),
            submitted_at=summary.created_at,
            records=titles.groups,
            multi_size_records=titles.multi_size,
            restrictions=build.display_restrictions,
            tag_links=tuple(link for tag in build.display_tags if (link := tag.definition.page_link)),
            unofficial_tags=build.unresolved.names(),
            description=build.description,
            completed=build.completion_time,
            completion_evidence=build.completion_evidence,
            media=[BuildMedia.from_item(item) for item in PublishedMediaItem.linked(build)],
            original_message_url=build.original_link,
            links=BuildLinks(
                world_downloads=list(build.world_download_urls),
                schematics=list(build.schematic_urls),
            ),
            catalogue_entries=tuple(CatalogueEntry.model_validate(entry) for entry in build.catalogue_entries),
            sponsor=(
                None
                if build.sponsor is None
                else BuildSponsor(
                    installation_id=build.sponsor.installation_id,
                    display_name=build.sponsor.display_name,
                    address=build.sponsor.address,
                    description=build.sponsor.description,
                    # PublicSponsor validates and normalizes this into an AnyHttpUrl string on
                    # construction, and pydantic validates it again here; only the synthesized
                    # __init__ signature insists on the parsed field type.
                    website_url=build.sponsor.website_url,  # pyright: ignore[reportArgumentType]
                )
            ),
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class BuildEditReview(BuildDetail):
    """Current build detail with the vote that will decide the proposed edit."""

    review_vote_id: int
    review_url: str

    @classmethod
    def from_detail(cls, detail: BuildDetail, vote_id: int, review_url: str) -> Self:
        return cls(
            **{field.name: getattr(detail, field.name) for field in fields(detail)},
            review_vote_id=vote_id,
            review_url=review_url,
        )
