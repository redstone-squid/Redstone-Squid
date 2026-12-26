"""Canonical values passed from synchronized drafts into build creation."""

import re
from dataclasses import dataclass
from enum import StrEnum
from typing import cast
from uuid import UUID

from squid.core.builds.domain import RESTRICTION_FIELDS, BuildCategory, BuildSpec, RestrictionField, ShowcaseTag
from squid.core.builds.domain.community import CommunityTag
from squid.core.builds.domain.credits import creator_names
from squid.core.builds.form import SubmissionOrigin
from squid.core.errors import ValidationError
from squid.core.i18n import tr
from squid.core.sponsors import PublicSponsor
from squid_i18n import md_tr

_STABLE_KEY = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
RESTRICTION_PROPOSAL_FIELDS: dict[str, RestrictionField] = {
    "wiring_restriction_proposals": "wiring_placement_restrictions",
    "animation_restriction_proposals": "animated_restrictions",
    "component_restriction_proposals": "component_restrictions",
}


class SubmissionCategory(StrEnum):
    """Stable categories accepted by the submission protocol."""

    DOOR = "door"
    EXTENDER = "extender"
    UTILITY = "utility"
    ENTRANCE = "entrance"
    OTHER = "other"

    @property
    def build_category(self) -> BuildCategory:
        return BuildCategory(self.value.title())


class SubmissionSchematicVisibility(StrEnum):
    """Submitter-selected visibility for an uploaded schematic."""

    REVIEWER_ONLY = "reviewer_only"
    PUBLIC_VIEW = "public_view"
    PUBLIC_DOWNLOAD = "public_download"


class SubmissionSchematicLicense(StrEnum):
    """Licenses offered by the pinned submission manifest."""

    CC_BY_4_0 = "cc_by_4_0"
    CC_BY_NC_4_0 = "cc_by_nc_4_0"
    CC0_1_0 = "cc0_1_0"
    ALL_RIGHTS_RESERVED = "all_rights_reserved"


class SchematicArtifactState(StrEnum):
    """Server-observed state of a schematic supplied for a draft."""

    ABSENT = "absent"
    PROCESSING = "processing"
    READY = "ready"
    REJECTED = "rejected"


class SubmissionAttentionReason(StrEnum):
    """Stable repair reasons shared by every submission transport."""

    UNKNOWN_FIELD = "unknown_field"
    REQUIRED = "required"
    WRONG_TYPE = "wrong_type"
    REQUIRED_VALUE = "required_value"
    BELOW_MINIMUM = "below_minimum"
    ABOVE_MAXIMUM = "above_maximum"
    TOO_SHORT = "too_short"
    TOO_LONG = "too_long"
    TOO_FEW_ITEMS = "too_few_items"
    TOO_MANY_ITEMS = "too_many_items"
    UNKNOWN_OPTION = "unknown_option"
    INCOMPATIBLE_EDITION = "incompatible_edition"
    SCHEMATIC_REQUIRED = "schematic_required"
    SCHEMATIC_PROCESSING = "schematic_processing"
    SCHEMATIC_REJECTED = "schematic_rejected"
    SCHEMATIC_PRIMARY_REQUIRED = "schematic_primary_required"
    MEDIA_PROCESSING = "media_processing"
    MEDIA_REJECTED = "media_rejected"
    SPONSOR_UNAVAILABLE = "sponsor_unavailable"
    TARGET_REJECTED = "target_rejected"
    RETRY_EXHAUSTED = "retry_exhausted"
    PERMISSION_REVOKED = "permission_revoked"


class FinalizationJobStatus(StrEnum):
    """Durable state of one source-draft finalization job."""

    PENDING = "pending"
    CLAIMED = "claimed"
    NEEDS_ATTENTION = "needs_attention"
    COMPLETED = "completed"
    DEAD = "dead"


@dataclass(frozen=True, slots=True)
class SubmissionAttentionIssue:
    """One actionable field/reason pair safe to return to a client."""

    field_id: str
    reason: SubmissionAttentionReason

    def __post_init__(self) -> None:
        if _STABLE_KEY.fullmatch(self.field_id) is None:
            field_id = self.field_id
            raise ValidationError(
                md_tr(
                    t"submissions-invalid-submission-attention = invalid submission attention field ID: {field_id!s}",
                )
            )


@dataclass(frozen=True, slots=True)
class SubmissionTags:
    """Approved stable keys, showcase tags with their raw values, and unapproved free-text proposals."""

    restriction_keys: tuple[str, ...] = ()
    restriction_proposals: tuple[str, ...] = ()
    showcase_tags: tuple[ShowcaseTag, ...] = ()
    restriction_proposal_fields: tuple[tuple[RestrictionField, str], ...] = ()
    pattern_keys: tuple[str, ...] = ()
    pattern_proposals: tuple[str, ...] = ()
    new_community_tags: tuple[CommunityTag, ...] = ()

    def __post_init__(self) -> None:
        _require_stable_keys(self.restriction_keys, "restriction")
        _require_stable_keys(self.pattern_keys, "pattern")
        _require_stable_keys(tuple(tag.key for tag in self.showcase_tags), "showcase tag")
        if any(field not in RESTRICTION_FIELDS or not name.strip() for field, name in self.restriction_proposal_fields):
            msg = "Restriction proposals need a known field and a nonblank name."
            raise ValidationError(msg)


@dataclass(frozen=True, slots=True)
class SchematicRightsPolicy:
    """Explicit publication grant for the uploaded schematic."""

    visibility: SubmissionSchematicVisibility
    license: SubmissionSchematicLicense | None
    rights_attested: bool

    def __post_init__(self) -> None:
        if self.visibility is SubmissionSchematicVisibility.PUBLIC_DOWNLOAD:
            if self.license is None or not self.rights_attested:
                msg = tr(
                    t"submissions-public-schematic-rights-required = "
                    t"public schematics require a license and rights attestation"
                )
                raise ValidationError(msg)
        elif self.visibility is SubmissionSchematicVisibility.PUBLIC_VIEW:
            if self.license is not None or not self.rights_attested:
                msg = tr(
                    t"submissions-view-only-schematic-rights = "
                    t"view-only schematics require a rights attestation and take no license"
                )
                raise ValidationError(msg)
        elif self.license is not None or self.rights_attested:
            msg = tr(
                t"submissions-reviewer-schematics-carry = "
                t"reviewer-only schematics cannot carry a public distribution grant"
            )
            raise ValidationError(msg)


@dataclass(frozen=True, slots=True)
class VerifiedSubmissionArtifacts:
    """References to media and schematics that preparation found ready to use.

    These IDs come from stored processing results, rather than form answers.
    Constructing this value checks the IDs' shape; the readiness assessment is
    responsible for checking that processing succeeded.
    """

    normalized_media_upload_ids: tuple[UUID, ...] = ()
    schematic_id: UUID | None = None

    def __post_init__(self) -> None:
        identifiers = (*self.normalized_media_upload_ids, self.schematic_id)
        if any(identifier is not None and identifier.int == 0 for identifier in identifiers):
            msg = tr(t"submissions-verified-artifact-identifiers = verified artifact identifiers cannot be nil UUIDs")
            raise ValidationError(msg)
        if len(self.normalized_media_upload_ids) != len(set(self.normalized_media_upload_ids)):
            msg = tr(t"submissions-normalized-media-upload = normalized media upload identifiers must be unique")
            raise ValidationError(msg)


@dataclass(frozen=True, slots=True)
class SubmissionArtifactReadiness:
    """Backend assessment of every artifact currently associated with a draft."""

    schematic_state: SchematicArtifactState = SchematicArtifactState.ABSENT
    schematic_id: UUID | None = None
    normalized_media_upload_ids: tuple[UUID, ...] = ()
    issues: tuple[SubmissionAttentionIssue, ...] = ()

    def __post_init__(self) -> None:
        if (self.schematic_state is SchematicArtifactState.READY) != (self.schematic_id is not None):
            msg = tr(
                t"submissions-ready-schematic-assessment = only a ready schematic assessment may expose an artifact ID"
            )
            raise ValidationError(msg)
        VerifiedSubmissionArtifacts(self.normalized_media_upload_ids, self.schematic_id)

    @property
    def artifacts(self) -> VerifiedSubmissionArtifacts:
        """Project this assessment into references safe for build creation."""
        return VerifiedSubmissionArtifacts(self.normalized_media_upload_ids, self.schematic_id)


@dataclass(frozen=True, slots=True)
class NormalizedSubmission:
    """Prepared submission retained as the input to a finalization attempt.

    It combines the submitted build with verified attachment references and
    sponsor details. Workers use this snapshot when creating the build, so
    retries do not reinterpret the client's original answers.
    """

    source_draft_id: UUID
    owner_account_id: int
    origin: SubmissionOrigin
    schema_id: str
    schema_revision: int
    spec: BuildSpec
    """The submitted build. Its restrictions and patterns are in `tags` as catalogue keys,
    `versions` holds the capture's export version when known, and `version_spec` the
    compatibility answer."""
    tags: SubmissionTags
    schematic_policy: SchematicRightsPolicy
    ai_generated: bool
    sponsor_attribution: bool
    artifacts: VerifiedSubmissionArtifacts
    source_installation_id: UUID | None = None
    sponsor: PublicSponsor | None = None
    tested_server: str | None = None

    @property
    def category(self) -> SubmissionCategory:
        return SubmissionCategory(cast(BuildCategory, self.spec.category).value.lower())

    @property
    def creators(self) -> tuple[str, ...]:
        """The legacy name-only view of primary contribution credits."""
        return tuple(creator_names(self.spec.credits))

    def __post_init__(self) -> None:
        if self.source_draft_id.int == 0 or self.owner_account_id < 1:
            msg = tr(t"submissions-normalized-submission-origin = normalized submission origin is invalid")
            raise ValidationError(msg)
        if self.schema_revision < 1 or not self.schema_id:
            msg = tr(t"submissions-normalized-submission-schema = normalized submission schema origin is invalid")
            raise ValidationError(msg)
        if self.spec.category is None:
            msg = "A normalized submission needs a category."
            raise ValidationError(msg)
        if self.origin is not SubmissionOrigin.PAPER and self.source_installation_id is not None:
            msg = tr(t"submissions-paper-installation-only = Only Paper submissions may retain an installation ID.")
            raise ValidationError(msg)
        if self.sponsor_attribution:
            if (
                self.origin is not SubmissionOrigin.PAPER
                or self.source_installation_id is None
                or self.sponsor is None
                or self.sponsor.installation_id != self.source_installation_id
            ):
                msg = tr(
                    t"submissions-sponsor-installation-match-required "
                    t"= Sponsor attribution requires a matching Paper installation projection."
                )
                raise ValidationError(msg)
        elif self.sponsor is not None:
            msg = tr(
                t"submissions-submission-retain-sponsor = A "
                t"submission cannot retain a sponsor projection when attribution was not requested."
            )
            raise ValidationError(msg)


@dataclass(frozen=True, slots=True)
class FinalizedBuild:
    """Stable build identity returned by retry-safe finalization."""

    build_id: int

    def __post_init__(self) -> None:
        if self.build_id < 1:
            msg = tr(t"submissions-finalized-build-identity = finalized build identity is invalid")
            raise ValidationError(msg)


@dataclass(frozen=True, slots=True)
class BuildSubmissionRejected:
    """Owner-repair issues returned when canonical build creation is refused."""

    issues: tuple[SubmissionAttentionIssue, ...]

    def __post_init__(self) -> None:
        if not self.issues:
            msg = tr(t"submissions-rejected-build-submission = rejected build submission requires at least one issue")
            raise ValidationError(msg)


type BuildSubmissionResult = FinalizedBuild | BuildSubmissionRejected


def _require_stable_keys(values: tuple[str, ...], label: str) -> None:
    if len(values) != len(set(values)):
        raise ValidationError(md_tr(t"submissions-keys-unique = {label} keys must be unique"))
    if any(_STABLE_KEY.fullmatch(value) is None for value in values):
        raise ValidationError(
            md_tr(
                t"submissions-keys-stable-lowercase = {label} keys must be stable lowercase identifiers",
            )
        )
