"""Application orchestration for account-owned revisioned drafts."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from enum import StrEnum
from typing import Protocol
from uuid import UUID, uuid7

from whenever import Instant

from squid.core.actors import Actor
from squid.core.builds.domain.compatibility import CompatibilityChoice
from squid.core.builds.domain.completion import CompletionDate
from squid.core.builds.domain.credits import name_credits
from squid.core.builds.domain.expansion import DoorParameterization
from squid.core.builds.domain.release_claims import BuildCompatibility, EditionClaims, ReleaseClaim
from squid.core.builds.form import IMPORT_PROVENANCE_REVISION, FormManifest, FormProgress, SubmissionOrigin
from squid.core.builds.form.manifest import (
    COMMUNITY_TAGS_REVISION,
    COMPLETION_DATE_REVISION,
    DOOR_EXPANSION_REVISION,
    RELEASE_CLAIMS_REVISION,
)
from squid.core.errors import InvalidStateError, JSONValue, ValidationError
from squid.core.i18n import tr
from squid.core.messages.domain import MessageSnapshot
from squid.core.pagination import FIRST_PAGE, Page, PageSelector
from squid.core.permissions.application.ports import PermissionUnitOfWork
from squid.core.permissions.domain import PermissionNode
from squid.core.permissions.domain.catalogue import BUILD_SUBMISSION_EDIT
from squid.core.permissions.errors import PermissionDeniedError
from squid.core.submissions.application.forms import FormManifestRegistry
from squid.core.submissions.domain import DraftChange, DraftSnapshot, DraftStatus
from squid.core.submissions.domain.build_edit import DraftEditSource
from squid.core.submissions.domain.events import DraftEditorAdded
from squid.core.submissions.domain.finalization import SubmissionAttentionIssue
from squid.core.submissions.domain.source_files import SubmissionSourceFile
from squid.core.submissions.errors import (
    DraftAccessDeniedError,
    DraftNotFoundError,
    DraftNotShareableError,
    DraftSchemaUnsupportedError,
    DraftStateConflictError,
    DraftValidationError,
)
from squid.core.unit_of_work import UnitOfWorkFactory
from squid.core.validation import FieldErrorCode, SimpleIssue
from squid.core.versions.domain import MinecraftVersion

DEFAULT_DRAFT_RETENTION_DAYS = 7
DEFAULT_ACCOUNT_DRAFT_CAPACITY = 10
DEFAULT_INFERRED_DRAFT_CAPACITY = 1_000
MAX_DRAFT_EDITORS = 10
INGESTION_OPTIONAL_FIELDS = frozenset(
    {
        "creators",
        "credits",
        "capture_width",
        "capture_height",
        "capture_depth",
        "source_version",
        "opening_width",
        "opening_height",
        "opening_depth",
        "door_orientation",
        "movement_orientation",
        "extension_length",
    }
)


def draft_actor_id(actor: Actor) -> int:
    """Require an identified permission subject without converting bare account IDs."""
    if not isinstance(actor, Actor):
        message = "Draft authorization requires an Actor."
        raise InvalidStateError(message)
    identifier = actor.linked_account_id
    if identifier is None or identifier < 1:
        raise DraftAccessDeniedError(reason="missing_account")
    return identifier


class DraftPermissions(Protocol):
    """Live permission checks used for staff correction of account-owned drafts."""

    async def require(
        self, subject: Actor, *nodes: PermissionNode | str, uow: PermissionUnitOfWork | None = None
    ) -> None: ...


class DraftAccess(StrEnum):
    COLLABORATORS_OR_STAFF = "collaborators_or_staff"
    OWNER_OR_STAFF = "owner_or_staff"


class DraftRole(StrEnum):
    """How an account reaches a draft.

    Invited editors can change answers. Staff reach drafts through `build.submission.edit`.
    """

    OWNER = "owner"
    EDITOR = "editor"
    STAFF = "staff"


@dataclass(frozen=True, slots=True)
class DraftViewer:
    role: DraftRole
    can_edit: bool
    can_discard: bool


@dataclass(frozen=True, slots=True)
class StoredDraft:
    """Draft answers together with expiry, source files, and preparation status."""

    snapshot: DraftSnapshot
    origin: SubmissionOrigin
    created_at: Instant
    updated_at: Instant
    expires_at: Instant | None
    source_installation_id: UUID | None = None
    preparation_issues: tuple[SubmissionAttentionIssue, ...] = ()
    preparation_retry_at: Instant | None = None
    inferred: bool = False
    submission_actor_account_id: int | None = None
    door_expansion: DoorParameterization | None = None
    """Expansion facts of a draft pinned before revision 20, which keeps them in `answers`."""
    source_messages: tuple[MessageSnapshot, ...] = ()
    source_files: tuple[SubmissionSourceFile, ...] = ()
    source_issues: tuple[str, ...] = ()
    inference_run_id: UUID | None = None
    preparation_attempt: UUID | None = None
    edit_source: DraftEditSource | None = None
    predecessor_id: int | None = None
    iteration_note: str | None = None
    editor_account_ids: frozenset[int] = frozenset()

    def __post_init__(self) -> None:
        if self.origin is not SubmissionOrigin.PAPER and self.source_installation_id is not None:
            msg = tr(t"submissions-paper-may-retain = Only Paper drafts may retain an installation ID.")
            raise ValidationError(msg)

    @property
    def account_ids(self) -> frozenset[int]:
        """The owner and editors."""
        return self.editor_account_ids | {self.snapshot.owner_account_id}

    def role_of(self, account_id: int) -> DraftRole:
        """The account's role, assuming it already passed the service's access check."""
        if account_id == self.snapshot.owner_account_id:
            return DraftRole.OWNER
        return DraftRole.EDITOR if account_id in self.editor_account_ids else DraftRole.STAFF

    def viewer(self, account_id: int) -> DraftViewer:
        editable = self.snapshot.status in {DraftStatus.EDITING, DraftStatus.NEEDS_ATTENTION}
        role = self.role_of(account_id)
        discardable = role is DraftRole.OWNER or (role is DraftRole.STAFF and self.ingested)
        return DraftViewer(role, editable, editable and discardable)

    @property
    def ingested(self) -> bool:
        """Whether the bot inferred this draft from Discord messages; see `INGESTION_OPTIONAL_FIELDS`."""
        return self.origin is SubmissionOrigin.DISCORD and self.inferred and self.inference_run_id is not None

    def expiry_after(self, touched_at: Instant, retention_days: int) -> Instant | None:
        """When the draft expires if it was last touched at `touched_at`.

        Ingested drafts never expire: nobody chose to start them, so a timer would only hide
        builds that still need staff correction.
        """
        if self.ingested:
            return None
        return touched_at.add(days=retention_days, days_assumed_24h_ok=True)

    def expired_at(self, now: Instant) -> bool:
        """Whether an unsubmitted draft has passed its expiry."""
        return self.snapshot.status is DraftStatus.EXPIRED or (
            self.snapshot.status in {DraftStatus.EDITING, DraftStatus.PROCESSING, DraftStatus.NEEDS_ATTENTION}
            and self.expires_at is not None
            and self.expires_at <= now
        )


@dataclass(frozen=True, slots=True)
class AppliedDraftChange:
    """Result of an atomic repository mutation, including idempotent replays."""

    draft: StoredDraft
    replayed: bool = False


@dataclass(frozen=True, slots=True)
class AppliedDraftUpgrade:
    """Result of moving a draft to a newer checked-in manifest revision."""

    draft: StoredDraft
    replayed: bool = False


@dataclass(frozen=True, slots=True)
class ValidatedDraft:
    """Answers checked against the draft's form revision, ready for artifact checks."""

    draft: StoredDraft
    normalized_answers: dict[str, JSONValue]


class DraftRepository(Protocol):
    """Store drafts and apply edits for SubmissionDraftService.

    An accepted edit replaces the answers and increments the draft revision
    together. Retrying its change key must not apply the edit twice, and a stale
    base revision must not overwrite a newer edit. The service checks access and
    form values; the repository enforces revision and replay checks when it writes.
    """

    async def list_attention(self, *, selector: PageSelector, page_size: int, now: Instant) -> Page[StoredDraft]: ...

    async def capacity_used(self, account_id: int, *, now: Instant) -> int: ...

    async def list_active_for_account(
        self,
        account_id: int,
        *,
        now: Instant,
        selector: PageSelector,
        page_size: int,
    ) -> Page[StoredDraft]: ...

    async def create(self, draft: StoredDraft, *, capacity: int = DEFAULT_ACCOUNT_DRAFT_CAPACITY) -> StoredDraft: ...

    async def get(self, draft_id: UUID) -> StoredDraft | None: ...

    async def replayed_change(
        self,
        draft_id: UUID,
        account_id: int,
        change: DraftChange,
        *,
        actor_account_id: int | None = None,
    ) -> AppliedDraftChange | None: ...

    async def apply_change(
        self,
        draft_id: UUID,
        account_id: int,
        change: DraftChange,
        *,
        updated_at: Instant,
        expires_at: Instant | None,
        actor_account_id: int | None = None,
    ) -> AppliedDraftChange: ...

    async def upgrade_manifest(
        self,
        draft_id: UUID,
        account_id: int,
        *,
        expected_revision: int,
        target_schema_revision: int,
        answers: Mapping[str, JSONValue],
        updated_at: Instant,
        expires_at: Instant | None,
    ) -> AppliedDraftUpgrade: ...

    async def delete_owned(self, draft_id: UUID, account_id: int) -> bool: ...

    async def add_editor(self, draft_id: UUID, account_id: int, *, limit: int) -> StoredDraft:
        """Add an editor while the draft row is locked; adding a current editor is a no-op.

        Raises DraftEditorLimitError when the draft already has `limit` editors.
        """
        ...

    async def remove_editor(self, draft_id: UUID, account_id: int) -> StoredDraft: ...

    async def expire_due(self, *, now: Instant, limit: int = 100) -> int: ...


class AccountDraftCapacity(Protocol):
    """Resolve staff-adjusted draft capacity for an account."""

    async def limit_for(self, account_id: int) -> int: ...


class FormRevisionMigration(Protocol):
    """Transform answers between two immutable manifests without persistence authority."""

    def migrate(
        self,
        draft: StoredDraft,
        source: FormManifest,
        target: FormManifest,
    ) -> Mapping[str, JSONValue]: ...


class CheckedInFormRevisionMigration:
    """Migrate compatible checked-in revisions while preserving answer field IDs."""

    def migrate(
        self,
        draft: StoredDraft,
        source: FormManifest,
        target: FormManifest,
    ) -> Mapping[str, JSONValue]:
        if source.schema_id != target.schema_id or target.revision != source.revision + 1:
            msg = tr(
                t"submissions-submission-form-revisions = "
                t"submission form revisions must be upgraded one checked-in revision at a time"
            )
            raise ValidationError(msg)
        source_fields = {field.id for field in source.fields_for(draft.snapshot.category)}
        target_fields = {field.id for field in target.fields_for(draft.snapshot.category)}
        answers = dict(draft.snapshot.answers)
        if source.revision == 4 and target.revision == 5 and "creators" in answers:
            names = answers.pop("creators")
            if isinstance(names, list):
                answers["credits"] = [
                    credit.to_json()
                    for credit in name_credits((item for item in names if isinstance(item, str)), legacy=True)
                ]
        if source.revision == 8 and target.revision == 9 and isinstance(keys := answers.get("showcase_tags"), list):
            answers["showcase_tags"] = [{"key": key} if isinstance(key, str) else key for key in keys]
        if source.revision < IMPORT_PROVENANCE_REVISION <= target.revision:
            answers.pop("ai_generated", None)
        if target.revision == DOOR_EXPANSION_REVISION and draft.edit_source is None and draft.door_expansion:
            answers["door_expansion"] = draft.door_expansion.model_dump(mode="json")
        if target.revision == RELEASE_CLAIMS_REVISION and draft.edit_source is None:
            value = answers.pop("version_compatibility", None)
            if isinstance(value, str):
                choice = CompatibilityChoice.parse(value)
                release = MinecraftVersion.parse(choice.version)
                claims = () if choice.server_only else (ReleaseClaim("exact", release.number),)
                answers["compatibility"] = BuildCompatibility((EditionClaims(release.edition, claims),)).to_json()
                if choice.server_key:
                    answers["tested_server"] = choice.option_value
        if target.revision == COMPLETION_DATE_REVISION and draft.edit_source is None:
            # Submissions ask for a date; free text the date can't hold is kept as the evidence.
            note = answers.pop("completion", None)
            if isinstance(note, str) and note.strip():
                known = CompletionDate.parse(note)
                answers["completion_date" if known is not None else "completion_evidence"] = (
                    str(known) if known is not None else note.strip()[:200]
                )
        if target.revision == COMMUNITY_TAGS_REVISION:
            # Empty legacy proposals are safe to drop. Names without a definition need the
            # original draft editor, so the removed-field check below refuses that upgrade.
            if not answers.get("showcase_tag_proposals"):
                answers.pop("showcase_tag_proposals", None)
            old_tags = answers.pop("showcase_tags", [])
            if isinstance(old_tags, list) and old_tags:
                answers["community_tags"] = [
                    tag["key"] for tag in old_tags if isinstance(tag, dict) and tag.get("value") is None
                ]
                answers["measurements"] = [
                    tag for tag in old_tags if isinstance(tag, dict) and tag.get("value") is not None
                ]
        removed_answers = answers.keys() & (source_fields - target_fields)
        if removed_answers:
            errors = tuple(
                SimpleIssue(field=field_id, code=FieldErrorCode.REMOVED_FIELD) for field_id in sorted(removed_answers)
            )
            raise DraftValidationError(errors)
        errors = target.answer_issues(
            draft.snapshot.category,
            answers,
            origin=draft.origin,
            require_complete=False,
        )
        if errors:
            raise DraftValidationError(errors)
        return answers


class FixedAccountDraftCapacity:
    """Use the same configured draft capacity for every account."""

    def __init__(self, limit: int = DEFAULT_ACCOUNT_DRAFT_CAPACITY) -> None:
        if limit < 1:
            msg = tr(t"submissions-draft-capacity-positive = draft capacity must be positive")
            raise InvalidStateError(msg)
        self._limit = limit

    async def limit_for(self, account_id: int) -> int:
        """Return the configured capacity; account ID is accepted for port compatibility."""
        del account_id
        return self._limit


class SubmissionDraftService:
    """Let clients create, resume, and edit account-owned submission drafts.

    A new draft uses the current form manifest. Edits are checked against that
    same manifest revision until the owner explicitly upgrades it, allowing a
    draft to be resumed even after the current form changes. Incomplete answers
    are allowed while editing; validate_for_finalization checks required fields.

    Access checks require an Actor and allow the owner, invited editors, or staff with
    submission-edit permission (see `DraftRole`). Transports construct that subject once
    and preserve it through service calls; an account ID cannot substitute for Discord roles
    or bot ownership.
    Writes use the draft repository's revision and replay checks, and this service
    commits them. SubmissionFinalizationService handles the later step of turning
    a completed draft into a queued build submission.
    """

    def __init__(
        self,
        manifests: FormManifestRegistry,
        capacity: AccountDraftCapacity | None = None,
        revision_migration: FormRevisionMigration | None = None,
        *,
        uow_factory: UnitOfWorkFactory[DraftUnitOfWork],
        retention_days: int = DEFAULT_DRAFT_RETENTION_DAYS,
        now: Callable[[], Instant] = Instant.now,
        inferred_capacity: int = DEFAULT_INFERRED_DRAFT_CAPACITY,
        permissions: DraftPermissions | None = None,
        actor: Actor,
    ) -> None:
        self._actor = actor
        if retention_days < 1 or inferred_capacity < 1:
            msg = tr(t"submissions-draft-retention-positive = draft retention must be positive")
            raise InvalidStateError(msg)
        self._uow_factory = uow_factory
        self._manifests = manifests
        self._capacity = capacity or FixedAccountDraftCapacity()
        self._revision_migration = revision_migration or CheckedInFormRevisionMigration()
        self._retention_days = retention_days
        self._now = now
        self._inferred_capacity = inferred_capacity
        self._permissions = permissions

    async def compose(
        self,
        *,
        owner_account_id: int,
        category: str,
        origin: SubmissionOrigin,
        client_capabilities: frozenset[str],
        locale: str | None,
        source_installation_id: UUID | None = None,
        edit_source: DraftEditSource | None = None,
        initial_answers: dict[str, JSONValue] | None = None,
        predecessor_id: int | None = None,
        iteration_note: str | None = None,
        now: Instant | None = None,
        draft_id: UUID | None = None,
        inferred: bool = False,
        source_messages: tuple[MessageSnapshot, ...] = (),
        source_files: tuple[SubmissionSourceFile, ...] = (),
        source_issues: tuple[str, ...] = (),
        inference_run_id: UUID | None = None,
    ) -> StoredDraft:
        """Return a new, unsaved draft pinned to the current schema revision; `create` saves it."""
        requester = draft_actor_id(self._actor)
        if requester != owner_account_id and not inferred:
            raise DraftAccessDeniedError(reason="owner_required")
        if (origin is SubmissionOrigin.PAPER) != (source_installation_id is not None):
            msg = tr(
                t"submissions-paper-installation-origin-required "
                t"= Paper drafts require server-derived installation identity."
            )
            raise ValidationError(msg)
        if inferred and origin is not SubmissionOrigin.DISCORD:
            message = "Inferred drafts require Discord source origin."
            raise ValidationError(message)
        manifest = (
            await self._manifests.edit(locale=locale) if edit_source else await self._manifests.current(locale=locale)
        )
        manifest.category(category)
        missing = manifest.unsupported_required_capabilities(category, client_capabilities, origin)
        if missing:
            raise DraftSchemaUnsupportedError(missing)
        created_at = now or self._now()
        stored = StoredDraft(
            snapshot=DraftSnapshot(
                id=draft_id or uuid7(),
                owner_account_id=owner_account_id,
                schema_id=manifest.schema_id,
                schema_revision=manifest.revision,
                category=category,
                answers=edit_source.answers if edit_source else (initial_answers or {}),
            ),
            edit_source=edit_source,
            predecessor_id=predecessor_id,
            iteration_note=iteration_note,
            origin=origin,
            created_at=created_at,
            updated_at=created_at,
            expires_at=None,
            source_installation_id=source_installation_id,
            inferred=inferred,
            source_messages=source_messages,
            source_files=source_files,
            source_issues=source_issues,
            inference_run_id=inference_run_id,
        )
        return replace(stored, expires_at=stored.expiry_after(created_at, self._retention_days))

    async def create(self, draft: StoredDraft) -> StoredDraft:
        """Save a draft from `compose`, within the owner's draft capacity.

        Saving one with the ID of a saved draft returns that draft, and saving an edit draft
        returns the owner's edit draft of the same build if they have one.
        """
        owner = draft.snapshot.owner_account_id
        limit = self._inferred_capacity if draft.inferred else await self._capacity.limit_for(owner)
        async with self._uow_factory() as uow:
            if draft_actor_id(self._actor) != owner:
                await self._require_staff(uow, self._actor)
            result = await uow.submission_drafts.create(draft, capacity=limit)
            await uow.commit()
            return result

    async def capacity(self) -> tuple[int, bool]:
        account_id = self._actor.require_account_id()
        limit = await self._capacity.limit_for(account_id)
        async with self._uow_factory() as uow:
            count = await uow.submission_drafts.capacity_used(account_id, now=self._now())
        return limit, count < limit

    async def list_active(self, *, selector: PageSelector = FIRST_PAGE, page_size: int = 20) -> Page[StoredDraft]:
        """Page active drafts the account owns or edits, most recently updated first."""
        account_id = self._actor.require_account_id()
        if not 1 <= page_size <= 50:
            raise InvalidStateError(tr(t"submissions-draft-page-size = Draft page size must be between 1 and 50."))
        async with self._uow_factory() as uow:
            return await uow.submission_drafts.list_active_for_account(
                account_id, selector=selector, page_size=page_size, now=self._now()
            )

    async def attention_inbox(self, *, selector: PageSelector = FIRST_PAGE, page_size: int = 20) -> Page[StoredDraft]:
        """Page correction work oldest first after checking current staff permission."""
        actor = self._actor
        async with self._uow_factory() as uow:
            draft_actor_id(actor)
            await self._require_staff(uow, actor)
            now = self._now()
            return await uow.submission_drafts.list_attention(selector=selector, page_size=page_size, now=now)

    async def get_owned(self, draft_id: UUID) -> StoredDraft:
        """Return one unexpired draft under strict owner authority."""
        account_id = self._actor.require_account_id()
        async with self._uow_factory() as uow:
            draft = await self.get_accessible_in(uow, draft_id, self._actor)
        self._require_owner(draft, account_id)
        return draft

    async def get_accessible(
        self, draft_id: UUID, *, access: DraftAccess = DraftAccess.COLLABORATORS_OR_STAFF
    ) -> StoredDraft:
        """Return one unexpired draft after checking the actor's role on it."""
        actor = self._actor
        async with self._uow_factory() as uow:
            return await self.get_accessible_in(uow, draft_id, actor, access=access)

    async def open_editor(self, draft_id: UUID) -> StoredDraft:
        """Bring an editable draft up to the current form in one transaction."""
        async with self._uow_factory() as uow:
            draft = await self.get_accessible_in(uow, draft_id, self._actor)
            if draft.snapshot.status not in {DraftStatus.EDITING, DraftStatus.NEEDS_ATTENTION}:
                return draft
            latest = await self._manifests.current(locale=None)
            if draft.snapshot.schema_revision == latest.revision:
                return draft
            if draft.snapshot.schema_revision > latest.revision:
                raise DraftSchemaUnsupportedError((draft.snapshot.schema_id,))
            source = await self._pinned_manifest(draft, None)
            for revision in range(source.revision + 1, latest.revision + 1):
                target = await self._manifests.get(source.schema_id, revision, locale=None)
                if target is None:
                    raise DraftSchemaUnsupportedError((source.schema_id,))
                answers = self._revision_migration.migrate(draft, source, target)
                upgraded = await uow.submission_drafts.upgrade_manifest(
                    draft_id,
                    draft.snapshot.owner_account_id,
                    expected_revision=draft.snapshot.revision,
                    target_schema_revision=revision,
                    answers=answers,
                    updated_at=draft.updated_at,
                    expires_at=draft.expires_at,
                )
                draft = upgraded.draft
                source = target
            await uow.commit()
            return draft

    async def get_accessible_in(
        self,
        uow: DraftUnitOfWork,
        draft_id: UUID,
        actor: Actor,
        *,
        access: DraftAccess = DraftAccess.COLLABORATORS_OR_STAFF,
    ) -> StoredDraft:
        """Check the supplied actor's access within the caller's transaction."""
        draft = await uow.submission_drafts.get(draft_id)
        if draft is None:
            raise DraftNotFoundError(draft_id)
        account_id = draft_actor_id(actor)
        role = draft.role_of(account_id)
        if role is DraftRole.STAFF or (access is DraftAccess.OWNER_OR_STAFF and role is DraftRole.EDITOR):
            try:
                await self._require_staff(uow, actor)
            except PermissionDeniedError:
                if role is DraftRole.EDITOR:
                    raise DraftAccessDeniedError(reason="owner_required") from None
                raise
        if draft.expired_at(self._now()):
            raise DraftStateConflictError(DraftStatus.EXPIRED.value, operation="access")
        return draft

    async def _require_staff(self, uow: DraftUnitOfWork, actor: Actor) -> None:
        if self._permissions is None:
            raise DraftAccessDeniedError(reason="permissions_unconfigured")
        await self._permissions.require(actor, BUILD_SUBMISSION_EDIT, uow=uow)

    async def delete(self, draft_id: UUID) -> None:
        """Delete a draft while it remains editable.

        Owners may delete their drafts. Staff may also discard ingested drafts, which never
        expire and would otherwise stay in the correction inbox.
        """
        account_id = self._actor.require_account_id()
        async with self._uow_factory() as uow:
            current = await self.get_accessible_in(uow, draft_id, self._actor)
            if not (current.ingested and current.role_of(account_id) is DraftRole.STAFF):
                self._require_owner(current, account_id)
            if current.snapshot.status not in {DraftStatus.EDITING, DraftStatus.NEEDS_ATTENTION}:
                raise DraftStateConflictError(current.snapshot.status.value, operation="delete")
            if not await uow.submission_drafts.delete_owned(draft_id, current.snapshot.owner_account_id):
                raise DraftNotFoundError(draft_id)
            await uow.commit()

    async def add_editor(self, draft_id: UUID, account_id: int) -> StoredDraft:
        """Let the owner invite an account to edit answers, and notify the new editor.

        Inviting the owner or a current editor changes nothing.

        Editors lose access when the draft is submitted. Afterwards, only the build's credits
        decide who maintains it.
        """
        async with self._uow_factory() as uow:
            draft = await self.get_accessible_in(uow, draft_id, self._actor, access=DraftAccess.OWNER_OR_STAFF)
            if draft.edit_source is not None:
                raise DraftNotShareableError
            if draft.snapshot.status not in {DraftStatus.EDITING, DraftStatus.NEEDS_ATTENTION}:
                raise DraftStateConflictError(draft.snapshot.status.value, operation="add_editor")
            if account_id == draft.snapshot.owner_account_id:
                return draft
            result = await uow.submission_drafts.add_editor(draft_id, account_id, limit=MAX_DRAFT_EDITORS)
            if account_id not in draft.editor_account_ids:
                await uow.emit(DraftEditorAdded(account_id, draft_id))
            await uow.commit()
            return result

    async def remove_editor(self, draft_id: UUID, account_id: int) -> StoredDraft:
        """Remove an editor. The owner can remove anyone; an editor can remove only themselves."""
        actor = self._actor
        async with self._uow_factory() as uow:
            access = (
                DraftAccess.COLLABORATORS_OR_STAFF
                if draft_actor_id(actor) == account_id
                else DraftAccess.OWNER_OR_STAFF
            )
            await self.get_accessible_in(uow, draft_id, actor, access=access)
            result = await uow.submission_drafts.remove_editor(draft_id, account_id)
            await uow.commit()
            return result

    async def expire_due(self, *, limit: int = 100, now: Instant | None = None) -> int:
        """Expire one bounded batch using the same authoritative service clock."""
        self._actor.require_worker()
        async with self._uow_factory() as uow:
            if not 1 <= limit <= 1_000:
                msg = tr(t"submissions-draft-expiry-limit = draft expiry limit must be between 1 and 1000")
                raise InvalidStateError(msg)
            result = await uow.submission_drafts.expire_due(now=now or self._now(), limit=limit)
            await uow.commit()
            return result

    async def apply_change(
        self, draft_id: UUID, change: DraftChange, *, locale: str | None, now: Instant | None = None
    ) -> AppliedDraftChange:
        """Validate and save an edit against the draft's expected revision.

        A previously accepted idempotency key returns the current draft snapshot
        without applying the change again. New edits are checked against the pinned
        manifest, then permissions and revision are checked again before commit.
        """
        actor = self._actor
        async with self._uow_factory() as uow:
            current = await self.get_accessible_in(uow, draft_id, actor)
            owner_id = current.snapshot.owner_account_id
            replayed = await uow.submission_drafts.replayed_change(
                draft_id, owner_id, change, actor_account_id=draft_actor_id(actor)
            )
            if replayed is not None:
                return replayed
        await self.validate_change(current, change, locale=locale)
        async with self._uow_factory() as uow:
            result = await self.persist_change_in(uow, current, actor, change, now=now)
            await uow.commit()
            return result

    async def validate_change(self, current: StoredDraft, change: DraftChange, *, locale: str | None) -> DraftSnapshot:
        """Validate a candidate against its pinned manifest without writing."""
        manifest = await self._pinned_manifest(current, locale)
        if current.edit_source is not None and any(
            op.field_id not in current.edit_source.answers for op in change.operations
        ):
            raise DraftAccessDeniedError
        candidate = current.snapshot.apply(change)
        errors = (
            manifest.transition_issues(
                candidate.category, current.snapshot.answers, candidate.answers, origin=current.origin
            )
            if current.edit_source
            else manifest.answer_issues(
                candidate.category, candidate.answers, origin=current.origin, require_complete=False
            )
        )
        if errors:
            raise DraftValidationError(errors)
        return candidate

    async def persist_change_in(
        self,
        uow: DraftUnitOfWork,
        current: StoredDraft,
        actor: Actor,
        change: DraftChange,
        *,
        now: Instant | None = None,
    ) -> AppliedDraftChange:
        """Persist a validated change with current authority and repository revision checks.

        The transaction owner commits this together with any operation outcome.
        """
        await self.get_accessible_in(uow, current.snapshot.id, actor)
        touched_at = now or self._now()
        return await uow.submission_drafts.apply_change(
            current.snapshot.id,
            current.snapshot.owner_account_id,
            change,
            updated_at=touched_at,
            expires_at=current.expiry_after(touched_at, self._retention_days),
            actor_account_id=draft_actor_id(actor),
        )

    async def upgrade_manifest(
        self,
        draft_id: UUID,
        *,
        expected_revision: int,
        target_revision: int,
        locale: str | None,
        now: Instant | None = None,
    ) -> AppliedDraftUpgrade:
        """Upgrade to the next form revision without dropping answered fields.

        If the draft already uses target_revision, return it as a replay before
        checking its editability or expected revision.
        """
        account_id = self._actor.require_account_id()
        current = await self.get_owned(draft_id)
        if current.snapshot.schema_revision == target_revision:
            return AppliedDraftUpgrade(current, replayed=True)
        if current.snapshot.status not in {DraftStatus.EDITING, DraftStatus.NEEDS_ATTENTION}:
            raise DraftStateConflictError(current.snapshot.status.value, operation="upgrade_manifest")
        source = await self._pinned_manifest(current, locale)
        target = await self._manifests.get(current.snapshot.schema_id, target_revision, locale=locale)
        if target is None:
            raise DraftSchemaUnsupportedError((f"{current.snapshot.schema_id}@{target_revision}",))
        answers = self._revision_migration.migrate(current, source, target)
        touched_at = now or self._now()
        async with self._uow_factory() as uow:
            latest = await self.get_accessible_in(uow, draft_id, self._actor)
            self._require_owner(latest, account_id)
            result = await uow.submission_drafts.upgrade_manifest(
                draft_id,
                account_id,
                expected_revision=expected_revision,
                target_schema_revision=target_revision,
                answers=answers,
                updated_at=touched_at,
                expires_at=latest.expiry_after(touched_at, self._retention_days),
            )
            await uow.commit()
            return result

    async def validate_for_finalization(self, draft_id: UUID, *, locale: str | None) -> ValidatedDraft:
        """Validate a pinned manifest without trusting client artifact assertions.

        The finalization service performs backend-owned artifact checks and atomically
        changes the draft state while enqueuing its durable job.
        """
        current = await self.get_accessible(draft_id)
        return await self.validate_snapshot(current, locale=locale)

    async def validate_snapshot(self, current: StoredDraft, *, locale: str | None) -> ValidatedDraft:
        """Validate answers against the manifest pinned by an accessible draft."""
        manifest = await self._pinned_manifest(current, locale)
        ingested = current.ingested
        answers = dict(current.snapshot.answers)
        if ingested:
            answers = {
                key: value
                for key, value in answers.items()
                if key not in INGESTION_OPTIONAL_FIELDS or value not in (None, "", [])
            }
        errors = manifest.answer_issues(
            current.snapshot.category,
            answers,
            origin=current.origin,
        )
        if ingested:
            errors = tuple(
                issue
                for issue in errors
                if issue.field not in INGESTION_OPTIONAL_FIELDS or issue.code != FieldErrorCode.REQUIRED
            )
        if errors:
            raise DraftValidationError(errors)
        normalized = manifest.visible_answers(
            current.snapshot.category,
            answers,
            origin=current.origin,
        )
        return ValidatedDraft(current, normalized)

    async def progress(self, draft: StoredDraft) -> FormProgress | None:
        """Count the draft's required answers, or return None if its form revision is retired."""
        manifest = await self._manifests.get(draft.snapshot.schema_id, draft.snapshot.schema_revision, locale=None)
        if manifest is None:
            return None
        return manifest.progress(
            draft.snapshot.category,
            draft.snapshot.answers,
            origin=draft.origin,
            optional=INGESTION_OPTIONAL_FIELDS if draft.ingested else frozenset(),
        )

    async def _pinned_manifest(self, draft: StoredDraft, locale: str | None) -> FormManifest:
        manifest = await self._manifests.get(
            draft.snapshot.schema_id,
            draft.snapshot.schema_revision,
            locale=locale,
        )
        if manifest is None:
            raise DraftSchemaUnsupportedError((draft.snapshot.schema_id,))
        return manifest

    @staticmethod
    def _require_owner(draft: StoredDraft, account_id: int) -> None:
        if draft.snapshot.owner_account_id != account_id:
            raise DraftAccessDeniedError(reason="owner_required")


class DraftUnitOfWork(PermissionUnitOfWork, Protocol):
    @property
    def submission_drafts(self) -> DraftRepository: ...
