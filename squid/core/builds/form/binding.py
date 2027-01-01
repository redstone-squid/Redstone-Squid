"""Read build form answers from a `BuildSpec`, and a spec from answers.

Most fields hold a spec value under another name or encoding: `opening_time` is a door's
`normal_opening_time`, and `door_orientation` is `"skydoor"` where the spec says `"Skydoor"`.
This module is the one place that pairs them. Catalogue fields (restrictions, patterns,
proposals and showcase tags) are left to callers: their answers are catalogue keys, and which
catalogue turns keys into names depends on the caller.
"""

from collections.abc import Mapping
from dataclasses import fields, replace
from typing import Any, cast

from pydantic import ValidationError as PydanticValidationError

from squid.core.builds.domain import (
    BuildSpec,
    DoorOrientation,
    DoorSpec,
    EntranceSpec,
    ExtenderSpec,
    FlyingMachineSpec,
    MediaLink,
)
from squid.core.builds.domain.completion import CompletionDate
from squid.core.builds.domain.credits import read_credits
from squid.core.builds.domain.door_form import DoorFormKind
from squid.core.builds.domain.expansion import ExpansionFormulas
from squid.core.builds.domain.measurements import BuildSize, DoorMeasurements
from squid.core.builds.domain.models import BuildKind
from squid.core.builds.domain.spec import LINK_KINDS
from squid.core.builds.domain.timing import TIMING_FIELDS, TimingConvention
from squid.core.builds.domain.version_spec import VersionSpec
from squid.core.errors import JSONValue, ValidationError
from squid.core.tags.official import OFFICIAL_TAGS

SPEC_FIELDS: Mapping[str, tuple[str, ...]] = {
    "display_name": ("display_name",),
    "description": ("description",),
    "credits": ("credits",),
    "dimensions": ("capture_width", "capture_height", "capture_depth"),
    "dimensions_approximate": ("dimensions_approximate", "capture_width", "capture_height", "capture_depth"),
    "reported_volume": ("reported_volume",),
    "reported_volume_approximate": ("reported_volume_approximate", "reported_volume"),
    "version_spec": ("version_spec",),
    "timing_convention": ("timing_convention",),
    "completion_time": ("completion_date", "completion"),
    "completion_evidence": ("completion_evidence",),
    "predecessor_id": ("earlier_version",),
    "iteration_note": ("iteration_note",),
    "links": ("links",),
    "server_address": ("server_ip",),
    "server_coordinates": ("coordinates",),
    "server_command": ("command_to_get_to_build",),
}
"""The answers behind each spec field, other than `details`."""

_TILE_OPENING = ("tile_opening_width", "tile_opening_height", "tile_opening_depth")
_TILE_SIZE = ("tile_width", "tile_height", "tile_depth")
_TILE_FACTS = ("tile_volume", "tile_opening_time", "tile_closing_time")
_NUMBERS = {**TIMING_FIELDS, "extension_length": "extension_length"}
_APPROXIMATION_FIELDS = {f"{name}_approximate": f"{_NUMBERS[name]}_approximate" for name in TIMING_FIELDS}
DETAIL_FIELDS: Mapping[str, tuple[str, ...]] = {
    "door_dimensions": ("opening_width", "opening_height", "opening_depth"),
    "orientation": ("door_orientation", "movement_orientation"),
    "parameterization": ("door_expansion", "door_form"),
    "modes": ("movement_modes",),
    "tile": (*_TILE_OPENING, *_TILE_SIZE, *_TILE_FACTS, "door_form"),
    **{name: (field_id,) for name, field_id in _NUMBERS.items()},
    **{f"{name}_approximate": (f"{_NUMBERS[name]}_approximate", _NUMBERS[name]) for name in TIMING_FIELDS},
}
"""The answers behind each field of `BuildSpec.details`."""

_EXTENDER_DIRECTIONS = {"Horizontal": "horizontal", "Upward": "vertical_up", "Downward": "vertical_down"}
_STORED_EXTENDER_DIRECTIONS = {answer: stored for stored, answer in _EXTENDER_DIRECTIONS.items()}


def answers_from_spec(spec: BuildSpec) -> dict[str, JSONValue]:
    """Return the spec's non-catalogue fields as answers.

    Unknown values are `None`.
    """
    known = CompletionDate.parse(spec.completion_time)
    answers: dict[str, JSONValue] = {
        "display_name": spec.display_name,
        "description": spec.description,
        "capture_width": spec.dimensions[0],
        "capture_height": spec.dimensions[1],
        "capture_depth": spec.dimensions[2],
        "reported_volume": spec.reported_volume,
        "reported_volume_approximate": spec.reported_volume_approximate or None,
        "dimensions_approximate": spec.dimensions_approximate or None,
        "version_spec": spec.version_spec.to_json() if spec.version_spec is not None else None,
        "credits": [credit.to_json() for credit in spec.credits],
        "links": [
            link.to_json() for link in {link.url: link for link in spec.links if link.media_type in LINK_KINDS}.values()
        ],
        "completion_date": str(known) if known is not None else None,
        "completion_evidence": spec.completion_evidence,
        "earlier_version": spec.predecessor_id,
        "iteration_note": spec.iteration_note,
        "server_ip": spec.server_address,
        "coordinates": spec.server_coordinates,
        "command_to_get_to_build": spec.server_command,
    }
    if known is None and spec.completion_time is not None:
        # A saved free-text note stays in `completion` until someone gives the date.
        answers["completion"] = spec.completion_time
    if (door := spec.door) is not None:
        answers |= {
            "opening_width": door.door_dimensions[0],
            "opening_height": door.door_dimensions[1],
            "opening_depth": door.door_dimensions[2],
            "door_form": spec.door_kind.value if spec.door_kind is not None else None,
            "door_orientation": spec.door_type.lower() if spec.door_type is not None else None,
            "door_expansion": door.parameterization.model_dump(mode="json")
            if door.parameterization is not None
            else None,
        }
        tile = door.tile or DoorMeasurements()
        answers |= dict(zip(_TILE_OPENING, tile.door_dimensions, strict=True))
        answers |= dict(zip(_TILE_SIZE, tile.size.dimensions, strict=True))
        facts = (tile.size.reported_volume, tile.normal_opening_time, tile.normal_closing_time)
        answers |= dict(zip(_TILE_FACTS, facts, strict=True))
    elif (entrance := spec.entrance) is not None:
        answers |= dict(zip(DETAIL_FIELDS["door_dimensions"], entrance.door_dimensions, strict=True))
    elif (extender := spec.extender) is not None:
        orientation = extender.orientation
        answers["movement_orientation"] = _EXTENDER_DIRECTIONS.get(orientation, orientation) if orientation else None
    elif (machine := spec.flying_machine) is not None:
        return answers | {"movement_modes": machine.to_answer()}
    else:
        return answers
    if spec.entrance is not None:
        answers["timing_convention"] = spec.timing_convention
    details = spec.details
    answers |= {
        field_id: getattr(details, name) or None
        for name, field_id in _APPROXIMATION_FIELDS.items()
        if hasattr(details, name)
    }
    return answers | {field_id: getattr(details, name) for name, field_id in _NUMBERS.items() if hasattr(details, name)}


def restriction_keys(answers: Mapping[str, JSONValue]) -> tuple[str, ...]:
    """The restrictions chosen in `answers`, with those its door type and "Sizes" answers stand for."""
    chosen = answers.get("restrictions")
    keys = [key for key in chosen if isinstance(key, str)] if isinstance(chosen, list) else []
    if answers.get("door_orientation") == "trapdoor":
        keys.append(OFFICIAL_TAGS.trapdoor.key)
    form = answers.get("door_form")
    if isinstance(form, str) and form in DoorFormKind:
        keys = DoorFormKind(form).with_tag(keys)
    return tuple(dict.fromkeys(keys))


def spec_from_answers(category: BuildKind | None, answers: Mapping[str, JSONValue]) -> BuildSpec:
    """Return a spec of `category` from the non-catalogue answers.

    Accepts incomplete drafts: a missing, blank or wrongly typed answer becomes an unknown value.
    Text is stripped.
    """

    def text(field_id: str) -> str | None:
        value = answers.get(field_id)
        return value.strip() or None if isinstance(value, str) else None

    def integer(field_id: str) -> int | None:
        value = answers.get(field_id)
        return value if isinstance(value, int) and not isinstance(value, bool) else None

    def links() -> tuple[MediaLink, ...]:
        value = answers.get("links")
        items = value if isinstance(value, list) else []
        readable: list[MediaLink] = []
        for item in items:
            try:
                readable.extend(MediaLink.read_list([item]))
            except ValidationError:
                continue
        return tuple(readable)

    def tile() -> DoorMeasurements | None:
        width, height, depth = map(integer, _TILE_OPENING)
        size = (integer("tile_width"), integer("tile_height"), integer("tile_depth"))
        volume, opening_time, closing_time = map(integer, _TILE_FACTS)
        measured = DoorMeasurements(
            door_dimensions=(width, height, depth),
            normal_opening_time=opening_time,
            normal_closing_time=closing_time,
            size=BuildSize(dimensions=size, reported_volume=volume),
        )
        return measured if measured != DoorMeasurements() else None

    convention = text("timing_convention")
    spec = BuildSpec(
        category=category,
        display_name=text("display_name"),
        description=text("description"),
        dimensions=(integer("capture_width"), integer("capture_height"), integer("capture_depth")),
        dimensions_approximate=answers.get("dimensions_approximate") is True,
        reported_volume=integer("reported_volume"),
        reported_volume_approximate=answers.get("reported_volume_approximate") is True,
        timing_convention=TimingConvention(convention)
        if convention is not None and convention in TimingConvention
        else None,
        version_spec=VersionSpec.from_json(answers["version_spec"])
        if answers.get("version_spec") is not None
        else None,
        credits=tuple(read_credits(answers.get("credits") or [])),
        links=tuple({link.url: link for link in links()}.values()),
        completion_time=text("completion_date") or text("completion"),
        completion_evidence=text("completion_evidence"),
        predecessor_id=integer("earlier_version"),
        iteration_note=text("iteration_note") if integer("earlier_version") is not None else None,
        server_address=text("server_ip"),
        server_coordinates=text("coordinates"),
        server_command=text("command_to_get_to_build"),
    )
    if isinstance(spec.details, DoorSpec):
        orientation = text("door_orientation") or "door"
        # Without an answer, the restrictions decide which of the two applies.
        form = text("door_form")
        try:
            expansion = ExpansionFormulas.model_validate(answers["door_expansion"])
        except KeyError, PydanticValidationError:
            expansion = None
        details = DoorSpec(
            orientation=cast(DoorOrientation, orientation.title()),
            door_dimensions=(integer("opening_width"), integer("opening_height"), integer("opening_depth")),
            parameterization=expansion if form in (None, DoorFormKind.EXPANDABLE) else None,
            tile=tile() if form in (None, DoorFormKind.TILEABLE) else None,
        )
    elif isinstance(spec.details, EntranceSpec):
        details = EntranceSpec(
            door_dimensions=(integer("opening_width"), integer("opening_height"), integer("opening_depth")),
        )
    elif isinstance(spec.details, ExtenderSpec):
        details = ExtenderSpec(orientation=_STORED_EXTENDER_DIRECTIONS.get(text("movement_orientation") or ""))
    elif isinstance(spec.details, FlyingMachineSpec):
        try:
            return replace(spec, details=FlyingMachineSpec.from_answer(answers.get("movement_modes") or []))
        except ValidationError:
            return spec
    else:
        return spec
    names = {field.name for field in fields(details)}
    values: dict[str, Any] = {name: integer(field_id) for name, field_id in _NUMBERS.items() if name in names}
    values.update(
        {name: answers.get(field_id) is True for name, field_id in _APPROXIMATION_FIELDS.items() if name in names}
    )
    return replace(spec, details=replace(details, **values))


__all__ = ["DETAIL_FIELDS", "SPEC_FIELDS", "answers_from_spec", "restriction_keys", "spec_from_answers"]
