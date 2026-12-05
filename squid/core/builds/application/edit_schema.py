"""Decode build edit patches before applying build validation rules."""

from collections.abc import Mapping
from typing import ClassVar, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator
from pydantic_core import PydanticCustomError

from squid.core.builds.application.editing import BuildEditPatch
from squid.core.builds.domain import ShowcaseTag
from squid.core.builds.domain.credits import Credit
from squid.core.builds.domain.expansion import DoorParameterization

_INVALID_VALUE = "value_error"

type InputDimensions = tuple[int | None, int | None, int | None]


class DoorPatch(BaseModel):
    """Opening dimensions and timings for entrances, plus door orientation and patterns."""

    model_config = ConfigDict(extra="forbid")

    parameterization: DoorParameterization | None = None
    door_dimensions: InputDimensions | None = None
    orientation: str | None = None
    patterns: list[str] | None = None
    opening_time: int | None = None
    closing_time: int | None = None
    visible_opening_time: int | None = None
    visible_closing_time: int | None = None

    # Wire name -> BuildEditPatch field name.
    _EDIT_FIELDS: ClassVar[Mapping[str, str]] = {
        "parameterization": "door_expansion",
        "door_dimensions": "door_dimensions",
        "orientation": "door_orientation_type",
        "patterns": "door_type",
        "opening_time": "normal_opening_time",
        "closing_time": "normal_closing_time",
        "visible_opening_time": "visible_opening_time",
        "visible_closing_time": "visible_closing_time",
    }

    @model_validator(mode="after")
    def _reject_invalid_clears(self) -> Self:
        non_nullable = {"door_dimensions", "patterns"}
        invalid = sorted(name for name in self.model_fields_set & non_nullable if getattr(self, name) is None)
        if invalid:
            msg = "fields cannot be null: {fields}"
            raise PydanticCustomError(_INVALID_VALUE, msg, {"fields": ", ".join(invalid)})
        return self

    def edit_attributes(self) -> dict[str, object]:
        """Flatten the supplied fields onto the application patch's names."""
        supplied = self.model_dump(exclude_unset=True)
        if "parameterization" in supplied:
            supplied["parameterization"] = self.parameterization
        return {self._EDIT_FIELDS[name]: value for name, value in supplied.items()}


class ExtenderPatch(BaseModel):
    """Partial changes to an extender's direction, reach, and timings in game ticks."""

    model_config = ConfigDict(extra="forbid")

    orientation: str | None = None
    extension_length: int | None = None
    extension_time: int | None = None
    retraction_time: int | None = None

    # Wire name -> BuildEditPatch field name.
    _EDIT_FIELDS: ClassVar[Mapping[str, str]] = {
        "orientation": "extender_orientation",
        "extension_length": "extension_length",
        "extension_time": "extension_time",
        "retraction_time": "retraction_time",
    }

    def edit_attributes(self) -> dict[str, object]:
        """Flatten the supplied fields onto the application patch's names."""
        supplied = self.model_dump(exclude_unset=True)
        return {self._EDIT_FIELDS[name]: value for name, value in supplied.items()}


class BuildPatch(BaseModel):
    """A partial build edit which preserves omitted versus explicitly cleared fields."""

    model_config = ConfigDict(extra="forbid")

    details_verified: bool = Field(default=False, strict=True)
    """Clear the import marker when true. False leaves it as it is."""
    display_name: str | None = None
    version_spec: str | None = None
    versions: list[str] | None = None
    """Canonical version names, such as "Java 1.20.4", replacing the build's versions."""
    showcase_tags: list[ShowcaseTag] | None = None
    """Approved showcase tags with their values, if they take one, replacing the build's showcase tags.

    A value is the raw text, such as "1.5" or "true", in the tag's canonical unit."""
    dimensions: InputDimensions | None = None
    door: DoorPatch | None = None
    extender: ExtenderPatch | None = None
    wiring_placement_restrictions: list[str] | None = Field(default=None, max_length=100)
    animated_restrictions: list[str] | None = Field(default=None, max_length=100)
    component_restrictions: list[str] | None = Field(default=None, max_length=100)
    miscellaneous_restrictions: list[str] | None = Field(default=None, max_length=100)
    locationality: str | None = Field(default=None, max_length=100)
    directionality: str | None = Field(default=None, max_length=100)
    extra_user_info: str | None = None
    credits: list[Credit] | None = None
    creators_ign: list[str] | None = Field(default=None, max_length=100, deprecated=True)
    image_urls: list[str] | None = None
    video_urls: list[str] | None = None
    world_download_urls: list[str] | None = None
    schematic_urls: list[str] | None = Field(default=None, max_length=100)
    render_urls: list[str] | None = Field(default=None, max_length=100)
    server_ip: str | None = None
    coordinates: str | None = None
    command_to_get_to_build: str | None = None
    completion_time: str | None = None

    @model_validator(mode="after")
    def _reject_invalid_clears(self) -> Self:
        if {"credits", "creators_ign"} <= self.model_fields_set:
            raise PydanticCustomError(_INVALID_VALUE, "Supply either credits or creators_ign.")
        non_nullable = {
            "versions",
            "showcase_tags",
            "dimensions",
            "door",
            "extender",
            "wiring_placement_restrictions",
            "animated_restrictions",
            "component_restrictions",
            "miscellaneous_restrictions",
            "locationality",
            "directionality",
            "creators_ign",
            "credits",
            "image_urls",
            "video_urls",
            "world_download_urls",
            "schematic_urls",
            "render_urls",
        }
        invalid = sorted(name for name in self.model_fields_set & non_nullable if getattr(self, name) is None)
        if invalid:
            msg = "fields cannot be null: {fields}"
            raise PydanticCustomError(_INVALID_VALUE, msg, {"fields": ", ".join(invalid)})
        return self

    def edit_attributes(self) -> dict[str, object]:
        """Flatten the supplied fields onto the application patch's names.

        ``door: null`` is rejected above, so a supplied ``door`` is always an
        object whose own set fields are the ones to apply.
        """
        attributes: dict[str, object] = self.model_dump(exclude_unset=True)
        if self.credits is not None:
            attributes["credits"] = list(self.credits)
        if self.showcase_tags is not None:
            attributes["showcase_tags"] = list(self.showcase_tags)
        attributes.pop("door", None)
        attributes.pop("extender", None)
        if self.door is not None:
            attributes.update(self.door.edit_attributes())
        if self.extender is not None:
            attributes.update(self.extender.edit_attributes())
        return attributes

    @classmethod
    def from_patch(cls, patch: BuildEditPatch) -> Self:
        """Validate a typed editor patch using the same rules as HTTP input."""
        attributes = patch.attributes()
        door = {wire: attributes.pop(name) for wire, name in DoorPatch._EDIT_FIELDS.items() if name in attributes}
        if door:
            attributes["door"] = door
        extender = {
            wire: attributes.pop(name) for wire, name in ExtenderPatch._EDIT_FIELDS.items() if name in attributes
        }
        if extender:
            attributes["extender"] = extender
        return cls.model_validate(attributes)
