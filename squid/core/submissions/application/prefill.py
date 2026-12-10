"""Convert collected build details into answers for a submission form.

Inference and the submit command produce a BuildSpec with human-readable tag names. Prefill
reads its answers through the build form binding and turns tag names into stable option keys
before a submission draft is created. Unrecognized or invalid values are reported
for review, while the original spec remains available to callers.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from squid.core.builds.domain import BuildSpec, UnresolvedTags
from squid.core.builds.form import (
    COMPATIBILITY_ATTESTATION_REVISION,
    ChoiceOption,
    FormManifest,
    SubmissionOrigin,
    match_choice,
)
from squid.core.builds.form.binding import answers_from_spec
from squid.core.builds.form.manifest import RELEASE_CLAIMS_REVISION
from squid.core.errors import JSONValue
from squid.core.submissions.application.forms import SubmissionFormService
from squid.core.submissions.domain.finalization import RESTRICTION_PROPOSAL_FIELDS
from squid.core.versions.domain import MinecraftVersion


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
    manifest = await forms.manifest(locale=None)
    options: dict[str, tuple[ChoiceOption, ...]] = {}
    for field in manifest.fields_for(category):
        if field.option_source is not None:
            options[field.option_source] = (await forms.options(field.option_source, category, locale=None)).options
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
    versions = options.get("approved_source_versions", ())
    values = answers_from_spec(
        source, revision=manifest.revision, releases=(MinecraftVersion.parse(option.label) for option in versions)
    )
    if COMPATIBILITY_ATTESTATION_REVISION <= manifest.revision < RELEASE_CLAIMS_REVISION:
        # The field became a compatibility choice that only the submitter can make.
        del values["version_compatibility"]
    asked = {field.id for field in manifest.fields_for(category)}
    for_origin = {field.id for field in manifest.fields_for(category) if origin in field.origins}
    answers: dict[str, JSONValue] = {
        "schematic_visibility": "reviewer_only",
        **{key: value for key, value in values.items() if key in asked and value is not None and value != []},
    }
    exact_version = match_choice(
        source.version_spec or (source.versions[0] if len(source.versions) == 1 else ""), versions
    )
    if manifest.revision < RELEASE_CLAIMS_REVISION and exact_version is not None:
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
        typed = proposal_fields.get(field, "restriction_proposals")
        # Since revision 16 only Discord imports keep a proposal's restriction type.
        destination = (
            "restrictions"
            if key is not None
            else typed
            if manifest.revision >= 7 and typed in for_origin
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
