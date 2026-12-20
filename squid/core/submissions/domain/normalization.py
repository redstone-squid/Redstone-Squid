"""Pure conversion from validated form values to canonical submission input."""

from collections.abc import Mapping, Sequence
from dataclasses import replace
from typing import cast
from uuid import UUID

from squid.core.builds.domain import ShowcaseTag, read_showcase_tags
from squid.core.builds.domain.community import CommunityTag
from squid.core.builds.domain.expansion import DoorParameterization
from squid.core.builds.form import SubmissionOrigin
from squid.core.builds.form.binding import spec_from_answers
from squid.core.builds.form.manifest import DOOR_EXPANSION_REVISION
from squid.core.errors import InvalidStateError, JSONValue
from squid.core.sponsors import PublicSponsor
from squid.core.submissions.domain import DraftSnapshot
from squid.core.submissions.domain.finalization import (
    RESTRICTION_PROPOSAL_FIELDS,
    NormalizedSubmission,
    SchematicRightsPolicy,
    SubmissionArtifactReadiness,
    SubmissionCategory,
    SubmissionSchematicLicense,
    SubmissionSchematicVisibility,
    SubmissionTags,
)
from squid_i18n import md_tr


def normalize_submission(
    draft: DraftSnapshot,
    answers: Mapping[str, JSONValue],
    readiness: SubmissionArtifactReadiness,
    sponsor: PublicSponsor | None,
    *,
    origin: SubmissionOrigin,
    ai_generated: bool = False,
    source_installation_id: UUID | None = None,
    door_expansion: DoorParameterization | None = None,
) -> NormalizedSubmission:
    """Convert validated form answers and resolved facts to a finalization payload.

    The caller supplies answers checked against the draft's form manifest,
    attachment readiness, and sponsor details. The build is read through the form
    binding; this step performs no database or service lookups.
    """
    visibility = SubmissionSchematicVisibility(_required_str(answers, "schematic_visibility"))
    public = visibility is SubmissionSchematicVisibility.PUBLIC_DOWNLOAD
    license_value = _optional_str(answers, "schematic_license") if public else None
    policy = SchematicRightsPolicy(
        visibility=visibility,
        license=SubmissionSchematicLicense(license_value) if license_value is not None else None,
        rights_attested=_required_bool(answers, "rights_attestation") if public else False,
    )
    spec = spec_from_answers(SubmissionCategory(draft.category).build_category, answers)
    if spec.door is not None and draft.schema_revision < DOOR_EXPANSION_REVISION:
        spec = replace(spec, details=replace(spec.door, parameterization=door_expansion))
    return NormalizedSubmission(
        source_draft_id=draft.id,
        owner_account_id=draft.owner_account_id,
        origin=origin,
        schema_id=draft.schema_id,
        schema_revision=draft.schema_revision,
        spec=spec,
        tags=SubmissionTags(
            restriction_keys=_string_tuple(answers, "restrictions"),
            restriction_proposals=_string_tuple(answers, "restriction_proposals"),
            showcase_tags=_showcase_tags(answers),
            new_community_tags=CommunityTag.read(answers.get("new_community_tags", [])),
            restriction_proposal_fields=tuple(
                (field, name)
                for field_id, field in RESTRICTION_PROPOSAL_FIELDS.items()
                for name in _string_tuple(answers, field_id)
            ),
            pattern_keys=_string_tuple(answers, "patterns"),
            pattern_proposals=_string_tuple(answers, "pattern_proposals"),
            showcase_proposals=_string_tuple(answers, "showcase_tag_proposals"),
        ),
        schematic_policy=policy,
        ai_generated=ai_generated,
        sponsor_attribution=(
            _required_bool(answers, "sponsor_attribution") if origin is SubmissionOrigin.PAPER else False
        ),
        artifacts=readiness.artifacts,
        source_installation_id=source_installation_id,
        sponsor=sponsor,
        tested_server=_optional_str(answers, "tested_server"),
    )


def _showcase_tags(answers: Mapping[str, JSONValue]) -> tuple[ShowcaseTag, ...]:
    if "community_tags" in answers or "measurements" in answers:
        return (
            *(ShowcaseTag(key) for key in _string_tuple(answers, "community_tags")),
            *read_showcase_tags(answers.get("measurements", [])),
        )
    # Drafts pinned before form revision 9 answer with bare keys.
    value = answers.get("showcase_tags", [])
    if isinstance(value, list) and all(isinstance(item, str) for item in value):
        return tuple(ShowcaseTag(key) for key in _string_tuple(answers, "showcase_tags"))
    return read_showcase_tags(value)


def _required_str(answers: Mapping[str, JSONValue], field_id: str) -> str:
    value = answers.get(field_id)
    if not isinstance(value, str):
        raise InvalidStateError(
            md_tr(
                t"submissions-field-not-string = validated field {field_id!s} is not a string",
            )
        )
    return value


def _optional_str(answers: Mapping[str, JSONValue], field_id: str) -> str | None:
    value = answers.get(field_id)
    if value is None:
        return None
    if not isinstance(value, str):
        raise InvalidStateError(
            md_tr(
                t"submissions-field-not-string = validated field {field_id!s} is not a string",
            )
        )
    return value


def _required_bool(answers: Mapping[str, JSONValue], field_id: str) -> bool:
    value = answers.get(field_id)
    if not isinstance(value, bool):
        raise InvalidStateError(
            md_tr(
                t"submissions-validated-field-not = validated field {field_id!s} is not a boolean",
            )
        )
    return value


def _string_tuple(answers: Mapping[str, JSONValue], field_id: str) -> tuple[str, ...]:
    value = answers.get(field_id, ())
    if (
        not isinstance(value, Sequence)
        or isinstance(value, str | bytes)
        or not all(isinstance(item, str) for item in value)
    ):
        raise InvalidStateError(
            md_tr(
                t"submissions-not-string-list = validated field {field_id!s} is not a string list",
            )
        )
    return tuple(cast(Sequence[str], value))
