"""Convert a saved build to edit-form answers, and changed answers back to a build state.

The Discord editor edits saved builds with the same sections and pickers as submission drafts
(see `squid.core.submissions.application.edit_form`). This module is the bridge in both directions:

1. `answers_from_build` turns a loaded build into answers keyed by edit-form field IDs. Catalogue
   fields (restrictions, patterns, versions) hold catalogue keys, as a draft's do, and showcase
   tags hold `{"key": ..., "value": ...}` objects.
2. The editor changes some answers.
3. `edited_state` compares the answers before and after and writes only what changed onto the
   build's `BuildState`.

Restrictions and patterns are stored on a build as display names, and some match no approved
tag. Those names are not in the picker, so they travel beside the answers as `unresolved` names:
the editor lists them, the user may remove them, and whatever remains is written back so a save
never drops them silently. Saving turns the names back into tags, so it does not matter which
restriction list a resolved name is sent in.

An answer that did not change never reaches the patch, so opening and saving a build without
touching a field cannot rewrite how that field is stored.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any, cast, get_args

from squid.core.builds.application.edit_values import BuildState
from squid.core.builds.domain import (
    Dimensions,
    MediaLink,
    MediaTypeLiteral,
    ShowcaseTag,
    UnresolvedTags,
    read_showcase_tags,
)
from squid.core.builds.domain.credits import name_credits, read_credits
from squid.core.builds.domain.tags import RESTRICTION_FIELDS
from squid.core.builds.models import Build, Door, Extender
from squid.core.errors import JSONValue
from squid.core.submissions.domain import ChoiceOption, match_choice
from squid.core.tags.domain import TagSemanticKind, assignment_value

type CatalogueOptions = Mapping[str, Sequence[ChoiceOption]]
"""Choices by option source, such as `approved_restrictions`, as the form option service returns them."""

_EXTENDER_DIRECTIONS = {"Horizontal": "horizontal", "Upward": "vertical_up", "Downward": "vertical_down"}
_STORED_EXTENDER_DIRECTIONS = {answer: stored for stored, answer in _EXTENDER_DIRECTIONS.items()}
_LINK_FIELDS: dict[MediaTypeLiteral, str] = {
    "image": "image_urls",
    "video": "video_urls",
    "world-download": "world_download_urls",
}


@dataclass(frozen=True, slots=True)
class BuildAnswers:
    """A saved build as edit-form answers, plus the names no catalogue entry matches."""

    answers: dict[str, JSONValue]
    unresolved: UnresolvedTags


def answers_from_build(build: Build, options: CatalogueOptions | None = None) -> BuildAnswers:
    """Return `build` as edit-form answers.

    `options` must hold the `approved_restrictions` and `approved_patterns` choices; names that
    match none of them become `unresolved` names, after the build's existing unresolved names.
    """
    answers: dict[str, JSONValue] = {
        "display_name": build.display_name,
        "description": build.description,
        "credits": [credit.to_json() for credit in build.credits],
        "capture_width": build.width,
        "capture_height": build.height,
        "capture_depth": build.depth,
        "versions": list(build.versions),
        "version_compatibility": build.version_spec,
        "completion": build.completion_time,
        "showcase_tags": [
            ShowcaseTag(assignment.definition.stable_key, assignment_value(assignment.value)).to_json()
            for assignment in build.tags
            if assignment.definition.semantic_kind is TagSemanticKind.SHOWCASE
        ],
        "image_urls": list(build.image_urls),
        "video_urls": list(build.video_urls),
        "world_download_urls": list(build.world_download_urls),
        "server_ip": build.server_address,
        "coordinates": build.server_coordinates,
        "command_to_get_to_build": build.server_command,
    }
    if build.ai_generated:
        answers["details_verified"] = False
    unresolved = UnresolvedTags.read(build.extra_info)
    if options is None:
        for field_id, kind in (("restrictions", TagSemanticKind.RESTRICTION), ("patterns", TagSemanticKind.PATTERN)):
            answers[field_id] = [
                assignment.definition.stable_key
                for assignment in build.tags
                if assignment.definition.semantic_kind is kind
            ]
    else:
        restriction_keys: list[JSONValue] = []
        for field_name in RESTRICTION_FIELDS:
            for name in getattr(build, field_name):
                key = match_choice(name, options.get("approved_restrictions", ()))
                if key is None:
                    unresolved = unresolved.add(restrictions=((field_name, name),))
                else:
                    restriction_keys.append(key)
        answers["restrictions"] = restriction_keys
        pattern_keys: list[JSONValue] = []
        for name in build.patterns:
            key = match_choice(name, options.get("approved_patterns", ()))
            if key is None:
                unresolved = unresolved.add(patterns=(name,))
            else:
                pattern_keys.append(key)
        answers["patterns"] = pattern_keys
    if isinstance(build, Door):
        answers |= {
            "opening_width": build.door_width,
            "opening_height": build.door_height,
            "opening_depth": build.door_depth,
            "door_orientation": build.orientation.lower() if build.orientation is not None else None,
            "opening_time": build.normal_opening_time,
            "visible_opening_time": build.visible_opening_time,
            "closing_time": build.normal_closing_time,
            "visible_closing_time": build.visible_closing_time,
            "opening_reset_time": build.opening_reset_time,
            "closing_reset_time": build.closing_reset_time,
        }
    if isinstance(build, Extender):
        answers |= {
            "movement_orientation": _EXTENDER_DIRECTIONS.get(build.orientation, build.orientation)
            if build.orientation is not None
            else None,
            "extension_length": build.extension_length,
            "extension_time": build.extension_time,
            "retraction_time": build.retraction_time,
        }
    return BuildAnswers(answers, unresolved)


def edited_state(
    state: BuildState,
    before: BuildAnswers,
    after: Mapping[str, JSONValue],
    unresolved: UnresolvedTags,
    options: CatalogueOptions,
) -> BuildState:
    """Return `state` with the answers that differ between `before` and `after`.

    `unresolved` is the set of unresolved names the user kept; removing one counts as a change.
    `options` must hold the catalogue choices used by `answers_from_build`, to turn keys back
    into names.
    """

    def changed(*field_ids: str) -> bool:
        return any(before.answers.get(field_id) != after.get(field_id) for field_id in field_ids)

    spec = state.spec
    fields: dict[str, Any] = {}
    simple = {
        "display_name": "display_name",
        "description": "description",
        "version_compatibility": "version_spec",
        "completion": "completion_time",
        "server_ip": "server_address",
        "coordinates": "server_coordinates",
        "command_to_get_to_build": "server_command",
    }
    for field_id, name in simple.items():
        if changed(field_id):
            fields[name] = _blank_as_none(after.get(field_id))
    if changed("credits"):
        fields["credits"] = tuple(read_credits(after.get("credits", [])))
    if changed("creators"):
        fields["credits"] = tuple(name_credits(_strings(after.get("creators")), legacy=True))
    if changed("versions"):
        fields["versions"] = _strings(after.get("versions"))
    if changed(*_LINK_FIELDS.values()):
        urls = {media_type: _strings(after.get(field_id)) for media_type, field_id in _LINK_FIELDS.items()}
        fields["links"] = tuple(
            MediaLink(url, media_type)
            for media_type in get_args(MediaTypeLiteral)
            for url in urls.get(media_type, [link.url for link in spec.links if link.media_type == media_type])
        )
    if changed("capture_width", "capture_height", "capture_depth"):
        fields["dimensions"] = _dimensions(after, "capture_width", "capture_height", "capture_depth")
    if changed("restrictions") or unresolved.restrictions != before.unresolved.restrictions:
        # Saving files resolved names under their tag's restriction type itself.
        fields |= {name: () for name in RESTRICTION_FIELDS}
        fields["miscellaneous_restrictions"] = _names(after.get("restrictions"), options, "approved_restrictions")
        fields["unresolved"] = replace(spec.unresolved, restrictions=unresolved.restrictions)
    if changed("patterns") or unresolved.patterns != before.unresolved.patterns:
        fields["patterns"] = _names(after.get("patterns"), options, "approved_patterns")
        fields["unresolved"] = replace(
            cast(UnresolvedTags, fields.get("unresolved", spec.unresolved)), patterns=unresolved.patterns
        )

    details: dict[str, Any] = {}
    timings = {
        "extension_length": "extension_length",
        "extension_time": "extension_time",
        "retraction_time": "retraction_time",
        "opening_time": "normal_opening_time",
        "visible_opening_time": "visible_opening_time",
        "closing_time": "normal_closing_time",
        "visible_closing_time": "visible_closing_time",
        "opening_reset_time": "opening_reset_time",
        "closing_reset_time": "closing_reset_time",
    }
    for field_id, name in timings.items():
        if changed(field_id):
            details[name] = _blank_as_none(after.get(field_id))
    if changed("opening_width", "opening_height", "opening_depth"):
        details["door_dimensions"] = _dimensions(after, "opening_width", "opening_height", "opening_depth")
    if changed("door_orientation"):
        orientation = after.get("door_orientation")
        details["orientation"] = orientation.title() if isinstance(orientation, str) else None
    if changed("movement_orientation"):
        details["orientation"] = _STORED_EXTENDER_DIRECTIONS.get(str(after.get("movement_orientation")))
    if details and spec.details is not None:
        fields["details"] = replace(spec.details, **details)

    showcase_tags = (
        read_showcase_tags(after.get("showcase_tags", [])) if changed("showcase_tags") else state.showcase_tags
    )
    verified = state.verified or (
        before.answers.get("details_verified") is False and after.get("details_verified") is True
    )
    return BuildState(replace(spec, **fields), showcase_tags, verified)


def _blank_as_none(value: JSONValue) -> JSONValue:
    return None if isinstance(value, str) and not value.strip() else value


def _strings(value: JSONValue) -> tuple[str, ...]:
    if not isinstance(value, list):
        return ()
    return tuple(item.strip() for item in value if isinstance(item, str) and item.strip())


def _dimensions(answers: Mapping[str, JSONValue], width: str, height: str, depth: str) -> Dimensions:
    return cast(Dimensions, (answers.get(width), answers.get(height), answers.get(depth)))


def _names(keys: JSONValue, options: CatalogueOptions, source: str) -> tuple[str, ...]:
    labels = {choice.value: choice.label for choice in options.get(source, ())}
    return tuple(labels[key] for key in _strings(keys) if key in labels)


__all__ = ["BuildAnswers", "CatalogueOptions", "answers_from_build", "edited_state"]
