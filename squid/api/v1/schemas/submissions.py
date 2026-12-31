"""Submission form and draft schemas.

The form describes fields and constraints; how they are drawn is the client's
decision.
"""

from collections.abc import Mapping
from datetime import datetime
from typing import Annotated, Literal, Self, cast
from uuid import UUID

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    JsonValue,
    TypeAdapter,
    WithJsonSchema,
    model_validator,
)

from squid.api.v1.schemas.submission_media import DraftMediaLimitsResponse
from squid.core.builds.domain.door_form import DoorFormKind
from squid.core.builds.domain.tags import UnresolvedTags
from squid.core.builds.form import (
    CategoryForm,
    ChoiceOption,
    ControlKind,
    FieldConstraints,
    FieldUnit,
    FormField,
    FormManifest,
    FormProgress,
    FormSection,
    SubmissionOrigin,
    ValueKind,
    VisibilityOperator,
    VisibilityRule,
)
from squid.core.builds.form.fields import ReleaseOption
from squid.core.errors import JSONValue
from squid.core.errors import ValidationError as DomainValidationError
from squid.core.submissions.application import (
    DraftPreparationSnapshot,
    FinalizationJobSnapshot,
    FormOptionSet,
    StoredDraft,
)
from squid.core.submissions.application.drafts import MAX_DRAFT_EDITORS, DraftRole, DraftViewer
from squid.core.submissions.domain import (
    DRAFT_CHANGE_KEY_MAX_LENGTH,
    DRAFT_CHANGE_KEY_MIN_LENGTH,
    DRAFT_CHANGE_KEY_PATTERN,
    DraftChange,
    DraftChangeKey,
    DraftStatus,
    FieldOperation,
    FieldOperationKind,
    FinalizationJobStatus,
    SubmissionAttentionReason,
)
from squid.core.submissions.domain.build_edit import EditFileSelection
from squid.core.versions.domain import Edition

StableIdentifier = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,63}$")]
ClientInstanceIdentifier = Annotated[str, Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_.:-]+$")]


def _draft_change_key(value: object) -> DraftChangeKey:
    if not isinstance(value, str):
        msg = "draft change key must be a string"
        raise ValueError(msg)  # noqa: TRY004 - Pydantic validators must raise ValueError, not TypeError.
    try:
        return DraftChangeKey(value)
    except DomainValidationError as error:
        raise ValueError(str(error)) from error


DraftChangeKeyInput = Annotated[
    DraftChangeKey,
    BeforeValidator(_draft_change_key),
    WithJsonSchema(
        {
            "type": "string",
            "minLength": DRAFT_CHANGE_KEY_MIN_LENGTH,
            "maxLength": DRAFT_CHANGE_KEY_MAX_LENGTH,
            "pattern": DRAFT_CHANGE_KEY_PATTERN,
        }
    ),
]
_JSON_VALUE = TypeAdapter(JsonValue)


type OptionValueType = Literal["text", "numeric", "boolean"]


class StrictSchema(BaseModel):
    """Base model which rejects contract fields unknown to this server."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, arbitrary_types_allowed=True)


class ChoiceOptionResponse(StrictSchema):
    """One stable selectable value and its localized display label."""

    # Tag options use stable keys, but version options are names such as "Java 1.21.4".
    value: Annotated[str, Field(min_length=1, max_length=120)]
    label: str
    edition: Edition | None = Field(default=None, exclude_if=lambda value: value is None)
    release: ReleaseOption | None = Field(default=None, exclude_if=lambda value: value is None)
    description: str | None = Field(default=None, exclude_if=lambda value: value is None)
    build_count: int | None = Field(default=None, exclude_if=lambda value: value is None)
    restriction_type: str | None = Field(default=None, exclude_if=lambda value: value is None)
    door_form: DoorFormKind | None = Field(default=None, exclude_if=lambda value: value is None)
    """The `door_form` answer this restriction needs, for restrictions about how a door grows."""
    applies_to: tuple[str, ...] = Field(default=(), exclude_if=lambda value: not value)
    value_type: OptionValueType | None
    """The value a showcase tag option takes with it; null when it takes none."""

    @classmethod
    def from_domain(cls, option: ChoiceOption) -> ChoiceOptionResponse:
        return cls(
            value=option.value,
            label=option.label,
            edition=option.edition,
            release=option.release,
            description=option.description,
            build_count=option.build_count,
            restriction_type=option.restriction_type,
            door_form=option.door_form,
            applies_to=option.applies_to,
            # ChoiceOption validates its value type against the same three names.
            value_type=cast(OptionValueType | None, option.value_type),
        )


class VisibilityRuleResponse(StrictSchema):
    """A condition controlling whether a field is shown, evaluated by any client."""

    field_id: StableIdentifier
    operator: VisibilityOperator
    value: JsonValue

    @classmethod
    def from_domain(cls, rule: VisibilityRule) -> VisibilityRuleResponse:
        return cls(field_id=rule.field_id, operator=rule.operator, value=_json_value(rule.value))


class FieldConstraintsResponse(StrictSchema):
    """Validation bounds interpreted the same way by clients and the server."""

    minimum: int | float | None
    maximum: int | float | None
    min_length: int | None
    max_length: int | None
    min_items: int | None
    max_items: int | None
    must_equal: JsonValue

    @classmethod
    def from_domain(cls, constraints: FieldConstraints) -> FieldConstraintsResponse:
        return cls(
            minimum=constraints.minimum,
            maximum=constraints.maximum,
            min_length=constraints.min_length,
            max_length=constraints.max_length,
            min_items=constraints.min_items,
            max_items=constraints.max_items,
            must_equal=_json_value(constraints.must_equal),
        )


class FormFieldResponse(StrictSchema):
    """One field that any supported submission renderer can present."""

    id: StableIdentifier
    label: str
    control: ControlKind
    value_kind: ValueKind
    required: bool
    help_text: str | None
    constraints: FieldConstraintsResponse
    options: list[ChoiceOptionResponse]
    option_source: str | None
    visible_when: VisibilityRuleResponse | None
    default: JsonValue
    repeatable: bool
    required_capability: str | None
    unit: FieldUnit | None
    origins: list[SubmissionOrigin]
    detail: bool
    """Most submitters leave this empty; a client may tuck it behind a "More" disclosure."""
    approximate_field: StableIdentifier | None
    """The boolean field marking this measurement approximate, to show inside this control."""
    proposals_field: StableIdentifier | None
    """The string list field for names missing from this field's options, to offer in its picker."""

    @classmethod
    def from_domain(cls, form_field: FormField) -> FormFieldResponse:
        return cls(
            id=form_field.id,
            label=form_field.label,
            control=form_field.control,
            value_kind=form_field.value_kind,
            required=form_field.required,
            help_text=form_field.help_text,
            constraints=FieldConstraintsResponse.from_domain(form_field.constraints),
            options=[ChoiceOptionResponse.from_domain(option) for option in form_field.options],
            option_source=form_field.option_source,
            visible_when=(
                None if form_field.visible_when is None else VisibilityRuleResponse.from_domain(form_field.visible_when)
            ),
            default=_json_value(form_field.default),
            repeatable=form_field.repeatable,
            required_capability=form_field.required_capability,
            unit=form_field.unit,
            origins=sorted(form_field.origins, key=lambda origin: origin.value),
            detail=form_field.detail,
            approximate_field=form_field.approximate_field,
            proposals_field=form_field.proposals_field,
        )


class FormSectionResponse(StrictSchema):
    """An ordered group of related form fields."""

    id: StableIdentifier
    title: str
    fields: list[FormFieldResponse]

    @classmethod
    def from_domain(cls, section: FormSection) -> FormSectionResponse:
        return cls(
            id=section.id,
            title=section.title,
            fields=[FormFieldResponse.from_domain(form_field) for form_field in section.fields],
        )


class CategoryFormResponse(StrictSchema):
    """A stable build category and its category-specific form sections."""

    code: StableIdentifier
    label: str
    sections: list[FormSectionResponse]
    section_order: list[str]
    """Every common and category section ID, in the order clients should show them."""

    @classmethod
    def from_domain(cls, manifest: FormManifest, category: CategoryForm) -> CategoryFormResponse:
        return cls(
            code=category.code,
            label=category.label,
            sections=[FormSectionResponse.from_domain(section) for section in category.sections],
            section_order=[section.id for section in manifest.sections(category.code)],
        )


class FormManifestResponse(StrictSchema):
    """One immutable submission form revision, drawn however the client chooses."""

    schema_id: str
    revision: int
    minimum_protocol: int
    maximum_protocol: int
    common_sections: list[FormSectionResponse]
    categories: list[CategoryFormResponse]

    @classmethod
    def from_domain(cls, manifest: FormManifest) -> FormManifestResponse:
        return cls(
            schema_id=manifest.schema_id,
            revision=manifest.revision,
            minimum_protocol=manifest.minimum_protocol,
            maximum_protocol=manifest.maximum_protocol,
            common_sections=[FormSectionResponse.from_domain(section) for section in manifest.common_sections],
            categories=[CategoryFormResponse.from_domain(manifest, category) for category in manifest.categories],
        )


class SavedBuildFormResponse(StrictSchema):
    revision: int
    category: str
    manifest: FormManifestResponse
    answers: dict[str, JsonValue]
    unresolved: UnresolvedTags


class FormOptionSetResponse(StrictSchema):
    """One revision of a category-aware dynamic option source."""

    source: StableIdentifier
    category: StableIdentifier
    revision: int
    options: list[ChoiceOptionResponse]

    @classmethod
    def from_domain(cls, option_set: FormOptionSet) -> FormOptionSetResponse:
        return cls(
            source=option_set.source,
            category=option_set.category,
            revision=option_set.revision,
            options=[ChoiceOptionResponse.from_domain(option) for option in option_set.options],
        )


class DraftCreateRequest(StrictSchema):
    """Request an empty account-owned draft pinned to the current form revision."""

    category: StableIdentifier
    split_revision: int | None = Field(default=None, ge=1)
    """Start an independent draft from this published revision (staff only)."""
    iteration_note: str | None = Field(default=None, min_length=1, max_length=500)
    source_build_id: int | None = Field(default=None, ge=1)
    origin: SubmissionOrigin
    client_capabilities: set[StableIdentifier] = Field(default_factory=set, max_length=64)
    draft_id: UUID | None = None
    """Create the draft with this ID, as `submission_draft_open_edit` gives an unsaved one.
    Creating it again returns the saved draft."""


class FieldOperationRequest(StrictSchema):
    """Set or unset exactly one stable form field."""

    operation_id: UUID
    field_id: StableIdentifier
    kind: FieldOperationKind
    value: JsonValue = None

    @model_validator(mode="after")
    def validate_operation(self) -> Self:
        FieldOperation(
            operation_id=self.operation_id,
            field_id=self.field_id,
            kind=self.kind,
            value=self.value,
        )
        return self

    def to_domain(self) -> FieldOperation:
        """Convert this JSON-safe operation to its domain value object."""
        return FieldOperation(
            operation_id=self.operation_id,
            field_id=self.field_id,
            kind=self.kind,
            value=self.value,
        )


class DraftChangeRequest(StrictSchema):
    """A group of field edits applied against an expected draft revision.

    Reuse the same idempotency_key when retrying the same change. The base_revision
    lets the service detect another edit made since the client read the draft.
    """

    base_revision: int = Field(ge=0)
    client_instance_id: ClientInstanceIdentifier
    idempotency_key: DraftChangeKeyInput
    operations: list[FieldOperationRequest] = Field(min_length=1, max_length=100)

    @model_validator(mode="after")
    def validate_change(self) -> Self:
        self.to_domain()
        return self

    def to_domain(self) -> DraftChange:
        """Convert this request to the atomic change the application layer applies."""
        return DraftChange(
            base_revision=self.base_revision,
            client_instance_id=self.client_instance_id,
            idempotency_key=self.idempotency_key,
            operations=tuple(operation.to_domain() for operation in self.operations),
        )


class SectionProgressResponse(StrictSchema):
    section_id: StableIdentifier
    required: int
    filled: int


class DraftProgressResponse(StrictSchema):
    """Required answers per section, counted the way finalization checks them."""

    sections: list[SectionProgressResponse]
    missing: list[StableIdentifier]
    """Visible required fields without an answer, in form order."""

    @classmethod
    def from_domain(cls, progress: FormProgress | None) -> DraftProgressResponse | None:
        if progress is None:
            return None
        return cls(
            sections=[
                SectionProgressResponse(section_id=item.section_id, required=item.required, filled=item.filled)
                for item in progress.sections
            ],
            missing=list(progress.missing),
        )


class DraftSourceMessageResponse(StrictSchema):
    """A Discord message the bot read to fill an inferred draft, as it was then."""

    content: str | None
    created_at: datetime | None
    url: str | None
    """Jump link; null when the channel is unknown or the message was a DM."""


class StoredDraftResponse(StrictSchema):
    """The compacted current state of one caller-owned draft."""

    viewer: DraftViewer
    id: UUID
    predecessor_id: int | None = None
    iteration_note: str | None = None
    source_build_id: int | None = None
    source_submission_id: UUID | None = None
    """The submission the source build is reviewed in, when it is not published yet."""
    source_revision: int | None = None
    source_answers: dict[str, JsonValue] | None = None
    """An edit draft's answers at `source_revision`; diff `answers` against them to show the changes."""
    schema_id: str
    schema_revision: int
    category: StableIdentifier
    revision: int
    status: DraftStatus
    answers: dict[str, JsonValue]
    origin: SubmissionOrigin
    created_at: datetime
    updated_at: datetime
    expires_at: datetime | None
    """Null for drafts ingested from build logs, which are kept until staff resolve them."""
    source_installation_id: UUID | None = None
    preparation_issues: list[SubmissionAttentionIssueResponse] = Field(default_factory=list)
    waiting_for_artifacts: bool = False
    progress: DraftProgressResponse | None = None
    """Null when this server does not serve the draft's form revision, as during a deploy."""
    inferred: bool = False
    """The bot filled the draft from a Discord post."""
    source_messages: list[DraftSourceMessageResponse] = Field(default_factory=list)
    unresolved_fields: list[str] = Field(default_factory=list)
    """Fields an inferred draft could not fill because the post's value did not fit the form."""

    @classmethod
    def from_domain(cls, draft: StoredDraft, progress: FormProgress | None, account_id: int) -> StoredDraftResponse:
        return cls(
            viewer=draft.viewer(account_id),
            id=draft.snapshot.id,
            predecessor_id=draft.predecessor_id,
            iteration_note=draft.iteration_note,
            source_build_id=draft.edit_source.build_id if draft.edit_source else None,
            source_submission_id=draft.edit_source.submission_id if draft.edit_source else None,
            source_revision=draft.edit_source.revision if draft.edit_source else None,
            source_answers=(
                {field_id: _json_value(value) for field_id, value in draft.edit_source.answers.items()}
                if draft.edit_source
                else None
            ),
            schema_id=draft.snapshot.schema_id,
            schema_revision=draft.snapshot.schema_revision,
            category=draft.snapshot.category,
            revision=draft.snapshot.revision,
            status=draft.snapshot.status,
            answers={field_id: _json_value(value) for field_id, value in draft.snapshot.answers.items()},
            origin=draft.origin,
            created_at=draft.created_at.to_stdlib(),
            updated_at=draft.updated_at.to_stdlib(),
            expires_at=draft.expires_at.to_stdlib() if draft.expires_at else None,
            source_installation_id=draft.source_installation_id,
            preparation_issues=[
                SubmissionAttentionIssueResponse(field_id=issue.field_id, reason=issue.reason)
                for issue in draft.preparation_issues
            ],
            waiting_for_artifacts=draft.preparation_retry_at is not None,
            progress=DraftProgressResponse.from_domain(progress),
            inferred=draft.inferred,
            # Only people who can open the draft see these, and inferred drafts come from the owner's own post.
            source_messages=[
                DraftSourceMessageResponse(
                    content=message.content,
                    created_at=message.created_at.to_stdlib() if message.created_at else None,
                    url=message.link,
                )
                for message in draft.source_messages
            ],
            unresolved_fields=list(draft.source_issues),
        )


class EditDraftResponse(StrictSchema):
    """A build's edit draft: the caller's saved one, or an unsaved one to start from."""

    draft: StoredDraftResponse
    saved: bool
    media_limits: DraftMediaLimitsResponse
    """What the draft may upload, which an unsaved draft cannot list yet."""


class DraftSummaryResponse(StrictSchema):
    """Compact active-draft metadata safe for cross-client discovery."""

    id: UUID
    role: DraftRole
    inferred: bool
    schema_id: str
    schema_revision: int
    category: StableIdentifier
    revision: int
    status: DraftStatus
    origin: SubmissionOrigin
    display_name: str | None
    source_build_id: int | None
    issue_count: int
    """Preparation issues from the last finalization request."""
    progress: DraftProgressResponse | None
    created_at: datetime
    updated_at: datetime
    expires_at: datetime | None

    @classmethod
    def from_domain(cls, draft: StoredDraft, progress: FormProgress | None, account_id: int) -> DraftSummaryResponse:
        display_name = draft.snapshot.answers.get("display_name")
        return cls(
            id=draft.snapshot.id,
            role=draft.role_of(account_id),
            inferred=draft.inferred,
            schema_id=draft.snapshot.schema_id,
            schema_revision=draft.snapshot.schema_revision,
            category=draft.snapshot.category,
            revision=draft.snapshot.revision,
            status=draft.snapshot.status,
            origin=draft.origin,
            display_name=display_name if isinstance(display_name, str) else None,
            source_build_id=draft.edit_source.build_id if draft.edit_source else None,
            issue_count=len(draft.preparation_issues),
            progress=DraftProgressResponse.from_domain(progress),
            created_at=draft.created_at.to_stdlib(),
            updated_at=draft.updated_at.to_stdlib(),
            expires_at=draft.expires_at.to_stdlib() if draft.expires_at else None,
        )


class DraftListResponse(StrictSchema):
    """Bounded active drafts one authenticated account owns or edits."""

    limit: int
    can_create: bool
    total: int
    drafts: list[DraftSummaryResponse] = Field(max_length=10)


class DraftEditorsResponse(StrictSchema):
    """Accounts that can change a draft's answers, by public account ID."""

    owner: UUID
    editors: list[UUID] = Field(max_length=MAX_DRAFT_EDITORS)

    @classmethod
    def from_domain(cls, draft: StoredDraft, public_ids: Mapping[int, UUID]) -> DraftEditorsResponse:
        return cls(
            owner=public_ids[draft.snapshot.owner_account_id],
            editors=sorted(public_ids[account_id] for account_id in draft.editor_account_ids),
        )


class DraftEditorRequest(StrictSchema):
    """Invite an account, by public ID, to edit a draft."""

    account_id: UUID


class DraftChangeResponse(StrictSchema):
    """The state produced by a draft change and whether it was a replay."""

    draft: StoredDraftResponse
    replayed: bool


class DraftSubmitRequest(StrictSchema):
    base_revision: int | None = Field(default=None, ge=0)
    files: EditFileSelection | None = None
    comment: str | None = Field(default=None, max_length=1000)


class DraftDuplicateRequest(StrictSchema):
    """Copy a draft for a client that supports these form capabilities."""

    client_capabilities: set[StableIdentifier] = Field(default_factory=set, max_length=64)


class DraftCategoryRequest(StrictSchema):
    """Move a draft to another build category."""

    base_revision: int = Field(ge=0)
    category: StableIdentifier


class DraftRebaseRequest(StrictSchema):
    """Move an edit draft onto its build's latest revision."""

    base_revision: int = Field(ge=0)


class SubmissionAttentionIssueResponse(StrictSchema):
    """One stable field-level reason that a submitter can act on."""

    field_id: StableIdentifier
    reason: SubmissionAttentionReason


class SubmissionAttemptResponse(StrictSchema):
    """Owner-visible state of durable draft finalization."""

    draft_id: UUID
    submission_id: UUID | None = None
    attempt_id: UUID
    attempt_number: int
    input_sha256: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")] | None
    draft_revision: int
    status: FinalizationJobStatus
    issues: list[SubmissionAttentionIssueResponse]
    build_id: int | None

    @classmethod
    def from_domain(cls, snapshot: FinalizationJobSnapshot) -> SubmissionAttemptResponse:
        return cls(
            draft_id=snapshot.draft_id,
            attempt_id=snapshot.job_id,
            submission_id=snapshot.submission_id,
            attempt_number=snapshot.attempt_number,
            input_sha256=snapshot.input_sha256,
            draft_revision=snapshot.draft_revision,
            status=snapshot.status,
            issues=[
                SubmissionAttentionIssueResponse(field_id=issue.field_id, reason=issue.reason)
                for issue in snapshot.issues
            ],
            build_id=snapshot.result.build_id if snapshot.result is not None else None,
        )


class DraftPreparationResponse(StrictSchema):
    """A finalization request waiting for files or corrections before an attempt can run."""

    draft_id: UUID
    draft_revision: int
    status: Literal["waiting_for_artifacts", "needs_attention"]
    issues: list[SubmissionAttentionIssueResponse]

    @classmethod
    def from_domain(cls, snapshot: DraftPreparationSnapshot) -> DraftPreparationResponse:
        return cls(
            draft_id=snapshot.draft_id,
            draft_revision=snapshot.draft_revision,
            status="waiting_for_artifacts" if snapshot.waiting_for_artifacts else "needs_attention",
            issues=[
                SubmissionAttentionIssueResponse(field_id=issue.field_id, reason=issue.reason)
                for issue in snapshot.issues
            ],
        )


def _json_value(value: JSONValue) -> JsonValue:
    """Normalize domain mappings and sequences to concrete JSON containers."""
    return _JSON_VALUE.validate_python(value)
