"""The builds and records filters an account can save, independent of the page or command that runs them."""

from abc import ABC, abstractmethod
from typing import Annotated, Literal, Self, get_args, override

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from squid.core.builds.application.queries import BuildListSort
from squid.core.builds.domain.models import (
    AttachmentKind,
    BuildKind,
    BuildListFilters,
    DoorOrientation,
    ExtenderDirectionLiteral,
)
from squid.core.builds.domain.opening_filter import DoorOpeningFilter
from squid.core.filters import MeasurementBounds, SetMatchMode
from squid.core.records.application.read_models import RecordListFilters, RecordListSort
from squid.core.records.domain.models import RecordCriterion
from squid.core.schematics.domain.flight import Flight
from squid.core.versions.domain import Edition

Measurement = Literal[
    "width",
    "height",
    "depth",
    "volume",
    "length",
    "opening_time",
    "closing_time",
    "visible_opening_time",
    "visible_closing_time",
    "opening_reset_time",
    "closing_reset_time",
    "extension_time",
    "retraction_time",
    "extension_reset_time",
    "retraction_reset_time",
    "speed",
    "push_limit",
    "pinhole_size",
    "piston_count",
]
Slugs = Annotated[tuple[Annotated[str, StringConstraints(min_length=1, max_length=200)], ...], Field(max_length=50)]
Bound = Annotated[int | float, Field(ge=0, le=2**31 - 1)]
_RELEASE_NUMBER = r"(?:Beta )?\d{1,5}\.\d{1,5}(?:\.\d{1,5})?(?:_\d{1,5})?"
RowId = Annotated[int, Field(ge=1, le=2**31 - 1)]


class MeasurementRange(BaseModel):
    """Inclusive bounds in blocks, pistons, game ticks or, for a speed, blocks per second."""

    model_config = ConfigDict(frozen=True, json_schema_serialization_defaults_required=True)

    measurement: Measurement
    min: Bound | None = None
    max: Bound | None = None

    @model_validator(mode="after")
    def _only_speed_has_fractions(self) -> Self:
        if self.measurement != "speed" and (isinstance(self.min, float) or isinstance(self.max, float)):
            msg = f"Bounds on {self.measurement} must be whole numbers."
            raise ValueError(msg)
        return self


class _ListingFilter(BaseModel, ABC):
    """Filters both listings take, with the defaults the list queries use."""

    model_config = ConfigDict(frozen=True, json_schema_serialization_defaults_required=True)

    q: Annotated[str, StringConstraints(strip_whitespace=True, max_length=1_000)] = ""
    kind: BuildKind | None = None
    """Null lists every kind."""
    opening: Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)] = ""
    door_orientation: DoorOrientation | None = None
    extender_direction: ExtenderDirectionLiteral | None = None
    flight: Flight | None = None
    patterns: Slugs = ()
    pattern_match: SetMatchMode = SetMatchMode.ANY
    restrictions: Slugs = ()
    restriction_match: SetMatchMode = SetMatchMode.ALL
    tags: Slugs = ()
    creators: Annotated[tuple[RowId, ...], Field(max_length=50)] = ()
    """Creator name IDs."""
    creator_match: SetMatchMode = SetMatchMode.ANY
    measurements: Annotated[tuple[MeasurementRange, ...], Field(max_length=len(get_args(Measurement)))] = ()
    attachments: Annotated[tuple[AttachmentKind, ...], Field(max_length=len(AttachmentKind))] = ()
    """Media a build must have, all of it."""

    @abstractmethod
    def criteria(self) -> BuildListFilters | RecordListFilters:
        """Return the list query's filters.

        Raises:
            ValidationError: The opening cannot be read.
        """

    @property
    def _bounds(self) -> MeasurementBounds:
        return tuple((each.measurement, each.min, each.max) for each in self.measurements)


class BuildsFilter(_ListingFilter):
    listing: Literal["builds"] = "builds"
    edition: Edition | None = None
    version: Annotated[str, StringConstraints(pattern=rf"^{_RELEASE_NUMBER}$")] | None = None
    """A release number such as 1.21.5."""
    sort: BuildListSort = BuildListSort.NEWEST

    @override
    def criteria(self) -> BuildListFilters:
        return BuildListFilters(
            categories=() if self.kind is None else (self.kind,),
            version=self.version,
            edition=self.edition,
            query=self.q,
            lenient_query=True,
            door_opening=DoorOpeningFilter.parse(self.opening),
            door_orientations=() if self.door_orientation is None else (self.door_orientation,),
            extender_directions=() if self.extender_direction is None else (self.extender_direction,),
            flight=self.flight,
            pattern_slugs=self.patterns,
            pattern_match=self.pattern_match,
            restriction_slugs=self.restrictions,
            restriction_match=self.restriction_match,
            tag_slugs=self.tags,
            creator_name_ids=self.creators,
            creator_match=self.creator_match,
            measurements=self._bounds,
            attachments=self.attachments,
        )


class RecordsFilter(_ListingFilter):
    listing: Literal["records"] = "records"
    edition: Edition
    version: Annotated[str, StringConstraints(pattern=rf"^([a-z][a-z0-9_-]{{0,63}}|{_RELEASE_NUMBER})$")] = "all_time"
    """A release number, an alias such as `up_to_date`, or `all_time`."""
    record_criteria: Annotated[tuple[RecordCriterion, ...], Field(max_length=len(RecordCriterion))] = ()
    """Empty lists every criterion."""
    view: Literal["series", "grid"] = "series"
    """How the website lays the records out."""
    sort: RecordListSort = RecordListSort.CATALOGUE

    @override
    def criteria(self) -> RecordListFilters:
        return RecordListFilters(
            query=self.q,
            build_kinds=() if self.kind is None else (self.kind,),
            criteria=self.record_criteria,
            edition=self.edition,
            version=self.version,
            door_opening=DoorOpeningFilter.parse(self.opening),
            door_orientations=() if self.door_orientation is None else (self.door_orientation,),
            extender_directions=() if self.extender_direction is None else (self.extender_direction,),
            flight=self.flight,
            pattern_slugs=self.patterns,
            pattern_match=self.pattern_match,
            restriction_slugs=self.restrictions,
            restriction_match=self.restriction_match,
            tag_slugs=self.tags,
            creator_name_ids=self.creators,
            creator_match=self.creator_match,
            measurements=self._bounds,
            attachments=self.attachments,
        )


type ListingFilter = Annotated[BuildsFilter | RecordsFilter, Field(discriminator="listing")]
