"""Read build form answers from a `BuildSpec`, and a spec from answers.

Most fields hold a spec value under another name or encoding: `opening_time` is a door's
`normal_opening_time`, and `door_orientation` is `"skydoor"` where the spec says `"Skydoor"`.
This module is the one place that pairs them. Catalogue fields (restrictions, patterns,
proposals and showcase tags) are left to callers: their answers are catalogue keys, and which
catalogue turns keys into names depends on the caller.
"""

from collections.abc import Iterable, Mapping
from dataclasses import fields, replace
from typing import Any, Literal, cast

from pydantic import ValidationError as PydanticValidationError

from squid.core.builds.domain import (
    BuildCategory,
    BuildSpec,
    DoorOrientationLiteral,
    DoorSpec,
    EntranceSpec,
    ExtenderSpec,
    MediaLink,
    creator_names,
)
from squid.core.builds.domain.completion import CompletionDate
from squid.core.builds.domain.credits import name_credits, read_credits
from squid.core.builds.domain.expansion import DoorParameterization
from squid.core.builds.domain.release_claims import BuildCompatibility
from squid.core.builds.domain.spec import ENTRANCE_TIMINGS, LINK_KINDS
from squid.core.builds.domain.timing import TimingConvention
from squid.core.builds.form.manifest import (
    COMPLETION_DATE_REVISION,
    CURRENT_SUBMISSION_SCHEMA_REVISION,
    DOOR_EXPANSION_REVISION,
    EXTENDER_RESET_TIMES_REVISION,
    GROUPED_CONTROLS_REVISION,
    ITERATION_LINK_REVISION,
    MEASUREMENT_PRECISION_REVISION,
    RELEASE_CLAIMS_REVISION,
    TIMING_CONVENTION_REVISION,
)
from squid.core.errors import JSONValue, ValidationError
from squid.core.versions.domain import MinecraftVersion

LINK_FIELDS: Mapping[str, Literal["image", "video", "world-download"]] = {
    "image_urls": "image",
    "video_urls": "video",
    "world_download_urls": "world-download",
}
"""Link fields by kind, before revision 16 put every link in `links`."""

SPEC_FIELDS: Mapping[str, tuple[str, ...]] = {
    "display_name": ("display_name",),
    "description": ("description",),
    "credits": ("credits", "creators"),
    "dimensions": ("capture_width", "capture_height", "capture_depth"),
    "dimensions_approximate": ("dimensions_approximate", "capture_width", "capture_height", "capture_depth"),
    "reported_volume": ("reported_volume",),
    "reported_volume_approximate": ("reported_volume_approximate", "reported_volume"),
    "compatibility": ("compatibility",),
    "versions": ("versions", "source_version"),
    "version_spec": ("version_compatibility",),
    "timing_convention": ("timing_convention",),
    "completion_time": ("completion_date", "completion"),
    "completion_evidence": ("completion_evidence",),
    "predecessor_id": ("earlier_version",),
    "iteration_note": ("iteration_note",),
    "links": ("links", *LINK_FIELDS),
    "server_address": ("server_ip",),
    "server_coordinates": ("coordinates",),
    "server_command": ("command_to_get_to_build",),
}
"""The answers behind each spec field, other than `details`."""

_NUMBERS = {
    "normal_opening_time": "opening_time",
    "visible_opening_time": "visible_opening_time",
    "normal_closing_time": "closing_time",
    "visible_closing_time": "visible_closing_time",
    "opening_reset_time": "opening_reset_time",
    "closing_reset_time": "closing_reset_time",
    "extension_length": "extension_length",
    "extension_time": "extension_time",
    "retraction_time": "retraction_time",
    "extension_reset_time": "extension_reset_time",
    "retraction_reset_time": "retraction_reset_time",
}
_APPROXIMATION_FIELDS = {f"{name}_approximate": f"{_NUMBERS[name]}_approximate" for name in ENTRANCE_TIMINGS}
DETAIL_FIELDS: Mapping[str, tuple[str, ...]] = {
    "door_dimensions": ("opening_width", "opening_height", "opening_depth"),
    "orientation": ("door_orientation", "movement_orientation"),
    "parameterization": ("door_expansion",),
    **{name: (field_id,) for name, field_id in _NUMBERS.items()},
    **{f"{name}_approximate": (f"{_NUMBERS[name]}_approximate", _NUMBERS[name]) for name in ENTRANCE_TIMINGS},
}
"""The answers behind each field of `BuildSpec.details`."""

_EXTENDER_DIRECTIONS = {"Horizontal": "horizontal", "Upward": "vertical_up", "Downward": "vertical_down"}
_STORED_EXTENDER_DIRECTIONS = {answer: stored for stored, answer in _EXTENDER_DIRECTIONS.items()}


def answers_from_spec(
    spec: BuildSpec,
    *,
    revision: int = CURRENT_SUBMISSION_SCHEMA_REVISION,
    releases: Iterable[MinecraftVersion] | None = None,
) -> dict[str, JSONValue]:
    """Return the spec's non-catalogue fields as answers for a form of `revision`.

    Unknown values are `None`. Revisions before 5 name creators instead of credits, links
    arrived in revision 6, and revision 16 lists them in one field. `versions` holds every version; a submission instead picks one
    `source_version` from its catalogue.
    """
    answers: dict[str, JSONValue] = {
        "display_name": spec.display_name,
        "description": spec.description,
        "capture_width": spec.dimensions[0],
        "capture_height": spec.dimensions[1],
        "capture_depth": spec.dimensions[2],
        "versions": list(spec.versions),
        "version_compatibility": spec.version_spec,
        "completion": spec.completion_time,
        "server_ip": spec.server_address,
        "coordinates": spec.server_coordinates,
        "command_to_get_to_build": spec.server_command,
    }
    if revision >= COMPLETION_DATE_REVISION:
        # An older free-text note stays in `completion` until someone gives the date.
        known = CompletionDate.parse(spec.completion_time)
        answers["completion_date"] = str(known) if known is not None else None
        answers["completion_evidence"] = spec.completion_evidence
        if known is not None or spec.completion_time is None:
            del answers["completion"]
    if revision >= ITERATION_LINK_REVISION:
        answers |= {"earlier_version": spec.predecessor_id, "iteration_note": spec.iteration_note}
    if revision >= RELEASE_CLAIMS_REVISION:
        declaration = spec.compatibility or BuildCompatibility.from_legacy(
            spec.version_spec,
            spec.versions,
            releases if releases is not None else (MinecraftVersion.parse(value) for value in spec.versions),
        )
        answers["compatibility"] = declaration.to_json()
        del answers["versions"], answers["version_compatibility"]
    if revision >= MEASUREMENT_PRECISION_REVISION:
        answers |= {
            "reported_volume": spec.reported_volume,
            "reported_volume_approximate": spec.reported_volume_approximate or None,
            "dimensions_approximate": spec.dimensions_approximate or None,
        }
        if (entrance := spec.entrance) is not None:
            answers |= {field_id: getattr(entrance, name) or None for name, field_id in _APPROXIMATION_FIELDS.items()}
    if revision >= TIMING_CONVENTION_REVISION and spec.entrance is not None:
        answers["timing_convention"] = spec.timing_convention
    if revision >= 5:
        answers["credits"] = [credit.to_json() for credit in spec.credits]
    else:
        answers["creators"] = list(creator_names(spec.credits))
    if revision >= GROUPED_CONTROLS_REVISION:
        kept = {link.url: link for link in spec.links if link.media_type in LINK_KINDS}
        answers["links"] = [link.to_json() for link in kept.values()]
    elif revision >= 6:
        for field_id, media_type in LINK_FIELDS.items():
            answers[field_id] = list(dict.fromkeys(link.url for link in spec.links if link.media_type == media_type))
    if (door := spec.door) is not None:
        answers |= {
            "opening_width": door.door_dimensions[0],
            "opening_height": door.door_dimensions[1],
            "opening_depth": door.door_dimensions[2],
            "door_orientation": door.orientation.lower() if door.orientation is not None else None,
        }
        if revision >= DOOR_EXPANSION_REVISION:
            answers["door_expansion"] = (
                door.parameterization.model_dump(mode="json") if door.parameterization is not None else None
            )
    elif (entrance := spec.entrance) is not None:
        answers |= dict(zip(DETAIL_FIELDS["door_dimensions"], entrance.door_dimensions, strict=True))
    elif (extender := spec.extender) is not None:
        orientation = extender.orientation
        answers["movement_orientation"] = _EXTENDER_DIRECTIONS.get(orientation, orientation) if orientation else None
    else:
        return answers
    if spec.extender is not None and revision < EXTENDER_RESET_TIMES_REVISION:
        return answers | {
            "extension_length": spec.extender.extension_length,
            "extension_time": spec.extender.extension_time,
            "retraction_time": spec.extender.retraction_time,
        }
    details = spec.details
    return answers | {field_id: getattr(details, name) for name, field_id in _NUMBERS.items() if hasattr(details, name)}


def spec_from_answers(category: BuildCategory | None, answers: Mapping[str, JSONValue]) -> BuildSpec:
    """Return a spec of `category` from the non-catalogue answers.

    Accepts incomplete drafts: a missing, blank or wrongly typed answer becomes an unknown value.
    Text is stripped.
    Credits come from `credits`, or from `creators` in forms before revision 5.
    """

    def text(field_id: str) -> str | None:
        value = answers.get(field_id)
        return value.strip() or None if isinstance(value, str) else None

    def integer(field_id: str) -> int | None:
        value = answers.get(field_id)
        return value if isinstance(value, int) and not isinstance(value, bool) else None

    def strings(field_id: str) -> tuple[str, ...]:
        value = answers.get(field_id)
        items = value if isinstance(value, list) else []
        return tuple(item.strip() for item in items if isinstance(item, str) and item.strip())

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

    source_version = text("source_version")
    convention = text("timing_convention")
    spec = BuildSpec(
        category=category,
        display_name=text("display_name"),
        description=text("description"),
        dimensions=(integer("capture_width"), integer("capture_height"), integer("capture_depth")),
        dimensions_approximate=answers.get("dimensions_approximate") is True,
        reported_volume=integer("reported_volume"),
        reported_volume_approximate=answers.get("reported_volume_approximate") is True,
        versions=strings("versions") or ((source_version,) if source_version is not None else ()),
        version_spec=text("version_compatibility"),
        timing_convention=TimingConvention(convention)
        if convention is not None and convention in TimingConvention
        else None,
        compatibility=BuildCompatibility.from_json(answers["compatibility"])
        if answers.get("compatibility") is not None
        else None,
        credits=tuple(
            read_credits(answers["credits"]) if "credits" in answers else name_credits(strings("creators"), legacy=True)
        ),
        links=tuple(
            {
                link.url: link
                for link in (
                    *(
                        MediaLink(url, media_type)
                        for field_id, media_type in LINK_FIELDS.items()
                        for url in strings(field_id)
                    ),
                    *links(),
                )
            }.values()
        ),
        completion_time=text("completion_date") or text("completion"),
        completion_evidence=text("completion_evidence"),
        predecessor_id=integer("earlier_version"),
        iteration_note=text("iteration_note") if integer("earlier_version") is not None else None,
        server_address=text("server_ip"),
        server_coordinates=text("coordinates"),
        server_command=text("command_to_get_to_build"),
    )
    if isinstance(spec.details, DoorSpec):
        orientation = text("door_orientation")
        try:
            expansion = DoorParameterization.model_validate(answers["door_expansion"])
        except KeyError, PydanticValidationError:
            expansion = None
        details = DoorSpec(
            orientation=cast(DoorOrientationLiteral, orientation.title()) if orientation is not None else None,
            door_dimensions=(integer("opening_width"), integer("opening_height"), integer("opening_depth")),
            parameterization=expansion,
        )
    elif isinstance(spec.details, EntranceSpec):
        details = EntranceSpec(
            door_dimensions=(integer("opening_width"), integer("opening_height"), integer("opening_depth")),
        )
    elif isinstance(spec.details, ExtenderSpec):
        details = ExtenderSpec(orientation=_STORED_EXTENDER_DIRECTIONS.get(text("movement_orientation") or ""))
    else:
        return spec
    names = {field.name for field in fields(details)}
    values: dict[str, Any] = {name: integer(field_id) for name, field_id in _NUMBERS.items() if name in names}
    values.update(
        {name: answers.get(field_id) is True for name, field_id in _APPROXIMATION_FIELDS.items() if name in names}
    )
    return replace(spec, details=replace(details, **values))


__all__ = ["DETAIL_FIELDS", "LINK_FIELDS", "SPEC_FIELDS", "answers_from_spec", "spec_from_answers"]
