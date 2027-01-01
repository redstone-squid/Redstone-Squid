"""Edit requests in the `BuildSpec` vocabulary, as HTTP clients and editors send them.

Every field is optional. An omitted field stays as it is and a supplied one replaces the
build's value, so `document` returns only the supplied fields for `BuildState.edited`.
"""

from typing import Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from squid.core.builds.domain import Dimensions, DoorOrientation, MediaLink, ShowcaseTag
from squid.core.builds.domain.community import CommunityTag
from squid.core.builds.domain.credits import Credit
from squid.core.builds.domain.expansion import ExpansionFormulas
from squid.core.builds.domain.measurements import UNKNOWN_DIMENSIONS, DoorMeasurements
from squid.core.builds.domain.spec import MAX_REPORTED_VOLUME
from squid.core.builds.domain.timing import TimingConvention
from squid.core.builds.domain.version_spec import VersionSpec
from squid.core.errors import JSONValue, ValidationError
from squid.core.schematics.domain.flight import MovementMode


class _Changes(BaseModel):
    model_config = ConfigDict(extra="forbid")

    def document(self) -> dict[str, JSONValue]:
        """The supplied fields as edit-document JSON."""
        return self.model_dump(mode="json", exclude_unset=True, by_alias=True)


class EntranceChanges(_Changes):
    """Changes to an entrance's opening and its timings in game ticks."""

    door_dimensions: Dimensions = UNKNOWN_DIMENSIONS
    normal_opening_time: int | None = None
    normal_closing_time: int | None = None
    visible_opening_time: int | None = None
    visible_closing_time: int | None = None
    opening_reset_time: int | None = None
    closing_reset_time: int | None = None
    normal_opening_time_approximate: bool = False
    normal_closing_time_approximate: bool = False
    visible_opening_time_approximate: bool = False
    visible_closing_time_approximate: bool = False
    opening_reset_time_approximate: bool = False
    closing_reset_time_approximate: bool = False


class DoorChanges(EntranceChanges):
    """Changes to a door's opening, timings, orientation and expansion document."""

    orientation: DoorOrientation = "Door"
    parameterization: ExpansionFormulas | None = None
    """How the door expands. A tileable door has none."""
    tile: DoorMeasurements | None = None
    """One tile's opening, size and timings. Only a tileable door has one."""


class ExtenderChanges(_Changes):
    """Changes to an extender's direction, reach, and timings in game ticks.

    The direction is Horizontal, Upward or Downward; Up and Down are accepted too.
    """

    orientation: str | None = None
    extension_length: int | None = None
    extender_type: str | None = None
    extension_time: int | None = None
    retraction_time: int | None = None
    extension_reset_time: int | None = None
    retraction_reset_time: int | None = None
    extension_time_approximate: bool = False
    retraction_time_approximate: bool = False
    extension_reset_time_approximate: bool = False
    retraction_reset_time_approximate: bool = False


class FlyingMachineChanges(_Changes):
    """Changes to the movements a flying machine can repeat. A new list replaces the old one."""

    modes: list[MovementMode] = Field(default_factory=list, max_length=100)


class BuildChanges(_Changes):
    """Changes to a saved build. Lists replace the build's list."""

    comment: str | None = Field(default=None, max_length=1000)
    """An optional public comment explaining this change."""
    record_eligible: bool = Field(default=True, strict=True)
    details_verified: bool = Field(default=False, strict=True)
    """True marks automatically imported details as checked. False leaves the marker as it is."""
    display_name: str | None = None
    description: str | None = None
    dimensions: Dimensions = UNKNOWN_DIMENSIONS
    dimensions_approximate: bool = False
    reported_volume: int | None = Field(default=None, gt=0, le=MAX_REPORTED_VOLUME)
    reported_volume_approximate: bool = False
    version_spec: VersionSpec | None = None
    timing_convention: TimingConvention | None = None
    patterns: list[str] = Field(default_factory=list, max_length=100)
    wiring_placement_restrictions: list[str] = Field(default_factory=list, max_length=100)
    animated_restrictions: list[str] = Field(default_factory=list, max_length=100)
    component_restrictions: list[str] = Field(default_factory=list, max_length=100)
    miscellaneous_restrictions: list[str] = Field(default_factory=list, max_length=100)
    new_community_tags: list[CommunityTag] = Field(default_factory=list, max_length=5)
    showcase_tags: list[ShowcaseTag] = Field(default_factory=list)
    """Approved showcase tags with their values, if they take one.

    A value is the raw text, such as "1.5" or "true", in the tag's canonical unit."""
    credits: list[Credit] = Field(default_factory=list)
    links: list[MediaLink] = Field(default_factory=list, max_length=500)
    completion_time: str | None = None
    completion_evidence: str | None = Field(default=None, max_length=200)
    predecessor_id: int | None = Field(default=None, gt=0)
    """The published build this one is a later version of."""
    iteration_note: str | None = Field(default=None, max_length=500)
    server_address: str | None = None
    server_coordinates: str | None = None
    server_command: str | None = None
    details: DoorChanges | ExtenderChanges | EntranceChanges | FlyingMachineChanges = Field(
        default_factory=EntranceChanges
    )
    """Changes to the fields particular to the build's category. Omitted fields stay as they are."""

    @model_validator(mode="after")
    def validate_version_spec(self) -> Self:
        if "version_spec" in self.model_fields_set and self.version_spec is None:
            msg = "Select at least one Minecraft edition."
            raise ValidationError(msg)
        return self
