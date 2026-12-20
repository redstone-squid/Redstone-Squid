"""Strict serialization for versioned durable finalization payloads."""

from typing import Literal, cast
from uuid import UUID

from pydantic import BaseModel, ConfigDict
from pydantic import ValidationError as PydanticValidationError

from squid.core.builds.domain import BuildSpec, RestrictionField, ShowcaseTag
from squid.core.builds.domain.community import CommunityTag
from squid.core.builds.form import SubmissionOrigin
from squid.core.errors import DataIntegrityError, JSONValue
from squid.core.errors import ValidationError as DomainValidationError
from squid.core.sponsors import PublicSponsor
from squid.core.submissions.domain.finalization import (
    NormalizedSubmission,
    SchematicRightsPolicy,
    SubmissionSchematicLicense,
    SubmissionSchematicVisibility,
    SubmissionTags,
    VerifiedSubmissionArtifacts,
)


class _StrictPayloadModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class _RestrictionProposalPayload(_StrictPayloadModel):
    field: RestrictionField
    name: str


class _ShowcaseTagPayload(_StrictPayloadModel):
    key: str
    value: str | None = None


class _TagsPayload(_StrictPayloadModel):
    restriction_keys: list[str]
    restriction_proposals: list[str]
    showcase_tags: list[_ShowcaseTagPayload]
    restriction_proposal_fields: list[_RestrictionProposalPayload]
    pattern_keys: list[str]
    pattern_proposals: list[str]
    # Payloads queued before form revision 16 have no showcase proposals.
    showcase_proposals: list[str] = []
    new_community_tags: list[JSONValue] = []

    def to_domain(self) -> SubmissionTags:
        return SubmissionTags(
            restriction_keys=tuple(self.restriction_keys),
            restriction_proposals=tuple(self.restriction_proposals),
            showcase_tags=tuple(ShowcaseTag(tag.key, tag.value) for tag in self.showcase_tags),
            restriction_proposal_fields=tuple((value.field, value.name) for value in self.restriction_proposal_fields),
            pattern_keys=tuple(self.pattern_keys),
            pattern_proposals=tuple(self.pattern_proposals),
            showcase_proposals=tuple(self.showcase_proposals),
            new_community_tags=CommunityTag.read(self.new_community_tags),
        )


class _SchematicPolicyPayload(_StrictPayloadModel):
    visibility: str
    license: str | None
    rights_attested: bool

    def to_domain(self) -> SchematicRightsPolicy:
        return SchematicRightsPolicy(
            visibility=SubmissionSchematicVisibility(self.visibility),
            license=SubmissionSchematicLicense(self.license) if self.license is not None else None,
            rights_attested=self.rights_attested,
        )


class _ArtifactsPayload(_StrictPayloadModel):
    normalized_media_upload_ids: list[str]
    schematic_id: str | None

    def to_domain(self) -> VerifiedSubmissionArtifacts:
        return VerifiedSubmissionArtifacts(
            normalized_media_upload_ids=tuple(UUID(identifier) for identifier in self.normalized_media_upload_ids),
            schematic_id=UUID(self.schematic_id) if self.schematic_id is not None else None,
        )


class _SponsorPayload(_StrictPayloadModel):
    installation_id: str
    display_name: str | None
    address: str | None
    description: str | None
    website_url: str | None

    def to_domain(self) -> PublicSponsor:
        return PublicSponsor(
            installation_id=UUID(self.installation_id),
            display_name=self.display_name,
            address=self.address,
            description=self.description,
            website_url=self.website_url,
        )


class FinalizationPayload(_StrictPayloadModel):
    """The current durable schema. Migrations rewrite older schemas to it."""

    tested_server: str | None = None
    payload_schema: Literal[2]
    source_draft_id: str
    owner_account_id: int
    origin: str
    schema_id: str
    schema_revision: int
    spec: dict[str, JSONValue]
    """The submitted build as `BuildSpec.to_json` writes it."""
    sponsor_attribution: bool
    source_installation_id: str | None
    sponsor: _SponsorPayload | None
    tags: _TagsPayload
    schematic_policy: _SchematicPolicyPayload
    ai_generated: bool
    artifacts: _ArtifactsPayload

    def to_domain(self) -> NormalizedSubmission:
        return NormalizedSubmission(
            source_draft_id=UUID(self.source_draft_id),
            owner_account_id=self.owner_account_id,
            origin=SubmissionOrigin(self.origin),
            schema_id=self.schema_id,
            schema_revision=self.schema_revision,
            tested_server=self.tested_server,
            spec=BuildSpec.from_json(self.spec),
            tags=self.tags.to_domain(),
            schematic_policy=self.schematic_policy.to_domain(),
            ai_generated=self.ai_generated,
            sponsor_attribution=self.sponsor_attribution,
            artifacts=self.artifacts.to_domain(),
            source_installation_id=UUID(self.source_installation_id)
            if self.source_installation_id is not None
            else None,
            sponsor=self.sponsor.to_domain() if self.sponsor is not None else None,
        )


def encode_submission(submission: NormalizedSubmission) -> dict[str, object]:
    """Encode the one current schema, independent of category or sponsorship."""
    try:
        payload = FinalizationPayload.model_validate(_submission_document(submission))
        payload.to_domain()
    except (PydanticValidationError, DomainValidationError, TypeError, ValueError) as error:
        msg = "normalized submission cannot be encoded as a durable payload"
        raise DataIntegrityError(msg) from error
    return cast(dict[str, object], payload.model_dump(mode="json"))


def decode_submission(value: object) -> NormalizedSubmission:
    """Decode the current strict payload; other versions are rejected."""
    try:
        payload = FinalizationPayload.model_validate(value, strict=True)
        return payload.to_domain()
    except (PydanticValidationError, DomainValidationError, TypeError, ValueError) as error:
        msg = "persisted normalized submission payload is invalid"
        raise DataIntegrityError(msg) from error


def _submission_document(submission: NormalizedSubmission) -> dict[str, object]:
    return {
        "payload_schema": 2,
        "source_draft_id": str(submission.source_draft_id),
        "owner_account_id": submission.owner_account_id,
        "origin": submission.origin.value,
        "schema_id": submission.schema_id,
        "schema_revision": submission.schema_revision,
        "tested_server": submission.tested_server,
        "spec": submission.spec.to_json(),
        "tags": {
            "restriction_keys": list(submission.tags.restriction_keys),
            "restriction_proposals": list(submission.tags.restriction_proposals),
            "showcase_tags": [tag.to_json() for tag in submission.tags.showcase_tags],
            "restriction_proposal_fields": [
                {"field": field, "name": name} for field, name in submission.tags.restriction_proposal_fields
            ],
            "pattern_keys": list(submission.tags.pattern_keys),
            "pattern_proposals": list(submission.tags.pattern_proposals),
            "showcase_proposals": list(submission.tags.showcase_proposals),
            "new_community_tags": [tag.document() for tag in submission.tags.new_community_tags],
        },
        "schematic_policy": {
            "visibility": submission.schematic_policy.visibility.value,
            "license": (
                submission.schematic_policy.license.value if submission.schematic_policy.license is not None else None
            ),
            "rights_attested": submission.schematic_policy.rights_attested,
        },
        "ai_generated": submission.ai_generated,
        "sponsor_attribution": submission.sponsor_attribution,
        "source_installation_id": (
            str(submission.source_installation_id) if submission.source_installation_id is not None else None
        ),
        "sponsor": _sponsor_document(submission.sponsor),
        "artifacts": {
            "normalized_media_upload_ids": [str(value) for value in submission.artifacts.normalized_media_upload_ids],
            "schematic_id": (
                str(submission.artifacts.schematic_id) if submission.artifacts.schematic_id is not None else None
            ),
        },
    }


def _sponsor_document(sponsor: PublicSponsor | None) -> dict[str, object] | None:
    if sponsor is None:
        return None
    return {
        "installation_id": str(sponsor.installation_id),
        "display_name": sponsor.display_name,
        "address": sponsor.address,
        "description": sponsor.description,
        "website_url": sponsor.website_url,
    }
