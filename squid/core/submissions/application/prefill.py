"""Convert collected build details into answers for a submission form.

Inference and the submit command produce a BuildSpec with build field names and
human-readable tag names. Prefill maps these to the form's field IDs and stable option
keys before a submission draft is created. Unrecognized or invalid values are reported
for review, while the original spec remains available to callers.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from squid.core.actors import ActingContext
from squid.core.builds.domain import BuildSpec, UnresolvedTags, creator_names
from squid.core.builds.form import (
    COMPATIBILITY_ATTESTATION_REVISION,
    ChoiceOption,
    FormManifest,
    SubmissionOrigin,
    match_choice,
)
from squid.core.errors import JSONValue
from squid.core.submissions.application.forms import SubmissionFormService
from squid.core.submissions.domain.finalization import RESTRICTION_PROPOSAL_FIELDS
from squid.core.submissions.domain.links import LINK_FIELDS


@dataclass(frozen=True, slots=True)
class SubmissionPrefill:
    """Form answers plus facts requiring explicit correction instead of silent substitution."""

    category: str | None
    answers: dict[str, JSONValue]
    unresolved: tuple[str, ...]


async def prefill_submission(
    source: BuildSpec,
    forms: SubmissionFormService,
    *,
    origin: SubmissionOrigin,
) -> SubmissionPrefill:
    """Resolve display labels to stable option keys without guessing missing facts."""
    category = source.category.value.lower() if source.category is not None else None
    if category is None:
        return SubmissionPrefill(None, {}, ("category",))
    manifest = await forms.manifest(locale=None, context=ActingContext.current())
    options: dict[str, tuple[ChoiceOption, ...]] = {}
    for field in manifest.fields_for(category):
        if field.option_source is not None:
            options[field.option_source] = (
                await forms.options(field.option_source, category, locale=None, context=ActingContext.current())
            ).options
    return project_submission(source, manifest, options, origin=origin)


def project_submission(
    source: BuildSpec,
    manifest: FormManifest,
    options: Mapping[str, Sequence[ChoiceOption]],
    *,
    origin: SubmissionOrigin,
) -> SubmissionPrefill:
    """Project facts and retain unresolved field names for correction."""
    category = source.category.value.lower() if source.category is not None else None
    if category is None:
        return SubmissionPrefill(None, {}, ("category",))
    answers: dict[str, JSONValue] = {
        "schematic_visibility": "reviewer_only",
    }
    values: dict[str, JSONValue] = {
        "display_name": source.display_name,
        "description": source.description,
        **(
            {"credits": [credit.to_json(include_id=False) for credit in source.credits]}
            if manifest.revision >= 5
            else {"creators": creator_names(source.credits)}
        ),
        "capture_width": source.dimensions[0],
        "capture_height": source.dimensions[1],
        "capture_depth": source.dimensions[2],
        "version_compatibility": source.version_spec
        if manifest.revision < COMPATIBILITY_ATTESTATION_REVISION
        else None,
        "completion": source.completion_time,
    }
    if manifest.revision >= 6:
        values.update(
            {
                field_id: list(dict.fromkeys(link.url for link in source.links if link.media_type == media_type))
                for field_id, media_type in LINK_FIELDS.items()
            }
        )
    if (door := source.door) is not None:
        opening_width, opening_height, opening_depth = door.door_dimensions
        values.update(
            {
                "opening_width": opening_width,
                "opening_height": opening_height,
                "opening_depth": opening_depth,
                "door_orientation": door.orientation.lower() if door.orientation else None,
                "opening_time": door.normal_opening_time,
                "closing_time": door.normal_closing_time,
                "visible_opening_time": door.visible_opening_time,
                "visible_closing_time": door.visible_closing_time,
                "opening_reset_time": door.opening_reset_time,
                "closing_reset_time": door.closing_reset_time,
            }
        )
    elif (extender := source.extender) is not None:
        orientation = {"Horizontal": "horizontal", "Upward": "vertical_up", "Downward": "vertical_down"}.get(
            extender.orientation or ""
        )
        values.update(
            {
                "movement_orientation": orientation,
                "extension_length": extender.extension_length,
                "extension_time": extender.extension_time,
                "retraction_time": extender.retraction_time,
            }
        )
    answers.update({key: value for key, value in values.items() if value is not None and value != []})
    versions = options.get("approved_source_versions", ())
    exact_version = match_choice(
        source.version_spec or (source.versions[0] if len(source.versions) == 1 else ""), versions
    )
    if exact_version is not None:
        answers["source_version"] = exact_version
    # Names the resolver could not match still go through the catalog match below, so they become
    # proposals and reach the finalized build as unresolved names instead of disappearing.
    unresolved_tags = source.unresolved
    restrictions = UnresolvedTags().add(
        restrictions=[
            *((field, name) for field, names in source.restrictions.items() for name in names),
            *unresolved_tags.restrictions,
        ]
    )
    proposal_fields = {value: key for key, value in RESTRICTION_PROPOSAL_FIELDS.items()}
    for field, name in restrictions.restrictions:
        key = match_choice(name, options.get("approved_restrictions", ()))
        destination = (
            "restrictions"
            if key is not None
            else proposal_fields.get(field, "restriction_proposals")
            if manifest.revision >= 7
            else "restriction_proposals"
        )
        current = answers.setdefault(destination, [])
        assert isinstance(current, list)
        if (value := key if key is not None else name) not in current:
            current.append(value)
    patterns = [*source.patterns, *unresolved_tags.patterns]
    unresolved: list[str] = []
    for field_id, proposed_id, names, catalog in (("patterns", "pattern_proposals", patterns, "approved_patterns"),):
        if not names:
            continue
        known: list[JSONValue] = []
        proposed: list[JSONValue] = []
        for name in dict.fromkeys(names):
            key = match_choice(name, options.get(catalog, ()))
            if key is None:
                proposed.append(name)
            else:
                known.append(key)
        if known:
            answers[field_id] = known
        if proposed:
            answers[proposed_id] = proposed
    # Keep only values the pinned manifest can accept. The candidate snapshot retains
    # the original facts, so rejected values remain reviewable instead of being invented.
    for issue in manifest.validate_answers(category, answers, origin=origin, require_complete=False):
        answers.pop(issue, None)
        unresolved.append(issue)
    # Drop facts for fields this origin is not asked about, such as the exported version on Discord.
    visible = manifest.visible_answers(category, answers, origin=origin)
    answers = {field_id: value for field_id, value in answers.items() if field_id in visible}
    return SubmissionPrefill(category, answers, tuple(dict.fromkeys(unresolved)))
