"""PostgreSQL persistence for synchronized submission drafts."""

import json
from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from typing import Any, cast, override
from uuid import UUID

from pydantic import BaseModel, ConfigDict, JsonValue, TypeAdapter
from sqlalchemy import Select, delete, exists, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from whenever import Instant

from squid.core.accounts.domain import IdentityProvider
from squid.core.accounts.models import AccountIdentity
from squid.core.builds.domain import BuildStatus
from squid.core.builds.domain.credits import Credit, CreditKind, ProviderIdentity
from squid.core.builds.models import Build, BuildSourceConfirmation, BuildSourceMessage
from squid.core.creators.domain.names import CreditedNameCount
from squid.core.creators.domain.platforms import Platform
from squid.core.creators.domain.profiles import account_name
from squid.core.creators.infrastructure.attribution import attributed_credits
from squid.core.creators.models import Creator
from squid.core.edits.domain import OperationReuseError
from squid.core.errors import JSONValue
from squid.core.media.domain.jobs import MediaJobStatus
from squid.core.media.infrastructure.references import media_for_draft, retained_elsewhere
from squid.core.media.models import MediaProcessingJobRecord, MediaUploadRecord
from squid.core.messages.domain import MessageSnapshot
from squid.core.messages.models import Message
from squid.core.pagination import Page, PageSelector
from squid.core.persistence.advisory_locks import (
    AdvisoryLockNamespace,
    lock_key,
    lock_uuid,
)
from squid.core.persistence.paging import KeysetOrder
from squid.core.submissions.application import AppliedDraftChange, DraftRepository, StoredDraft
from squid.core.submissions.domain import (
    DraftChange,
    DraftRevisionConflictError,
    DraftSnapshot,
    DraftStatus,
    FieldOperation,
    FieldOperationKind,
)
from squid.core.submissions.domain.build_edit import DraftEditResult, DraftEditSource, DraftFileEdit, EditFileSelection
from squid.core.submissions.errors import (
    DraftAccessDeniedError,
    DraftCapacityExceededError,
    DraftEditorLimitError,
    DraftNotFoundError,
    DraftStateConflictError,
)
from squid.core.submissions.infrastructure.edit_files import BuildFileEditor
from squid.core.submissions.infrastructure.inference_codec import SOURCE_FILES
from squid.core.submissions.infrastructure.issues import decode_issues, encode_issues
from squid.core.submissions.models.entities import (
    SubmissionDraft,
    SubmissionDraftChange,
    SubmissionDraftEditor,
)
from squid.core.submissions.models.finalization import SubmissionFinalizationJob
from squid.core.submissions.models.schematics import DraftSchematicLink

_EDIT_RESULT = TypeAdapter(DraftEditResult)
_SOURCE_MESSAGES = TypeAdapter(tuple[MessageSnapshot, ...])
_EDIT_SOURCE = TypeAdapter(DraftEditSource)
_ACTIVE_STATUSES = (DraftStatus.EDITING, DraftStatus.PROCESSING, DraftStatus.NEEDS_ATTENTION)


_CREDIT_PREFERENCE = (IdentityProvider.JAVA, IdentityProvider.BEDROCK, IdentityProvider.DISCORD)
"""How a credit names each account identity, the preferred one first."""


class _FieldOperationJson(BaseModel):
    """The durable JSONB shape used to detect replay of a draft edit."""

    model_config = ConfigDict(extra="forbid", frozen=True, from_attributes=True)

    operation_id: UUID
    field_id: str
    kind: FieldOperationKind
    value: JsonValue = None


def _needing_attention[S: Select[Any]](statement: S, now: Instant) -> S:
    """Keep unexpired drafts waiting on staff, excluding those waiting on attachment processing."""
    return statement.where(
        SubmissionDraft.status == DraftStatus.NEEDS_ATTENTION,
        SubmissionDraft.preparation_retry_at.is_(None),
        SubmissionDraft.unexpired(now),
    )


class PostgresDraftRepository(DraftRepository):
    """Serialize draft edits and retain accepted changes for replay detection.

    Methods use the caller's transaction and do not commit. User-created drafts
    have per-account capacity; inferred drafts share one global capacity limit.
    """

    def __init__(self, active_session: Callable[[], AsyncSession]) -> None:
        self._active_session = active_session

    @override
    async def list_attention(self, *, selector: PageSelector, page_size: int, now: Instant) -> Page[StoredDraft]:
        session = self._active_session()
        order = KeysetOrder("oldest", SubmissionDraft.created_at, SubmissionDraft.id, descending=False)
        page = await order.page(
            session, _needing_attention(select(SubmissionDraft), now), selector, page_size=page_size
        )
        return page.with_items(await _with_related(session, page.items))

    @override
    async def capacity_used(self, account_id: int, *, now: Instant) -> int:
        return (
            await self._active_session().scalar(
                select(func.count())
                .select_from(SubmissionDraft)
                .where(
                    SubmissionDraft.owner_account_id == account_id,
                    SubmissionDraft.status.in_(_ACTIVE_STATUSES),
                    SubmissionDraft.unexpired(now),
                    SubmissionDraft.inferred.is_(False),
                )
            )
            or 0
        )

    @override
    async def list_active_for_account(
        self,
        account_id: int,
        *,
        now: Instant,
        selector: PageSelector,
        page_size: int,
    ) -> Page[StoredDraft]:
        session = self._active_session()
        filters = (
            or_(
                SubmissionDraft.owner_account_id == account_id,
                exists().where(
                    SubmissionDraftEditor.draft_id == SubmissionDraft.id,
                    SubmissionDraftEditor.account_id == account_id,
                ),
            ),
            SubmissionDraft.status.in_(_ACTIVE_STATUSES),
            SubmissionDraft.unexpired(now),
        )
        order = KeysetOrder("newest", SubmissionDraft.updated_at, SubmissionDraft.id, descending=True)
        page = await order.page(session, select(SubmissionDraft).where(*filters), selector, page_size=page_size)
        return page.with_items(await _with_related(session, page.items))

    @override
    async def create(self, draft: StoredDraft, *, capacity: int = 10) -> StoredDraft:
        """Serialize quota checks and creation; stable source IDs replay before consuming capacity."""
        if capacity < 1:
            message = "Draft capacity must be positive."
            raise ValueError(message)
        model = _to_model(draft)
        session = self._active_session()
        await lock_key(
            session,
            "inferred" if draft.inferred else f"account:{draft.snapshot.owner_account_id}",
            namespace=AdvisoryLockNamespace.SUBMISSION_DRAFT_CAPACITY,
        )
        existing = await session.get(SubmissionDraft, model.id)
        if existing is not None:
            if existing.owner_account_id != model.owner_account_id:
                raise DraftAccessDeniedError
            if (
                existing.schema_id,
                existing.schema_revision,
                existing.origin,
                existing.inferred,
                existing.source_installation_id,
                existing.source_messages,
                existing.source_files,
                existing.inference_run_id,
            ) != (
                model.schema_id,
                model.schema_revision,
                model.origin,
                model.inferred,
                model.source_installation_id,
                model.source_messages,
                model.source_files,
                model.inference_run_id,
            ):
                raise DraftStateConflictError(existing.status.value, operation="create")
            return (await _with_related(session, (existing,)))[0]
        if draft.edit_source is not None:
            resumed = await self.active_edit(model.owner_account_id, draft.edit_source.build_id)
            if resumed is not None:
                return resumed
        count_query = (
            select(func.count())
            .select_from(SubmissionDraft)
            .where(
                SubmissionDraft.status.in_(_ACTIVE_STATUSES),
                SubmissionDraft.unexpired(func.now()),
                SubmissionDraft.inferred.is_(draft.inferred),
            )
        )
        if not draft.inferred:
            count_query = count_query.where(SubmissionDraft.owner_account_id == draft.snapshot.owner_account_id)
        if (await session.scalar(count_query) or 0) >= capacity:
            raise DraftCapacityExceededError(capacity)
        session.add(model)
        return _to_stored(model)

    async def active_edit(self, account_id: int, build_id: int) -> StoredDraft | None:
        session = self._active_session()
        model = await session.scalar(
            select(SubmissionDraft)
            .where(
                SubmissionDraft.owner_account_id == account_id,
                SubmissionDraft.edit_source["build_id"].as_integer() == build_id,
                SubmissionDraft.status.in_(_ACTIVE_STATUSES),
                SubmissionDraft.unexpired(func.now()),
            )
            .order_by(SubmissionDraft.updated_at.desc(), SubmissionDraft.id)
            .limit(1)
        )
        return None if model is None else (await _with_related(session, (model,)))[0]

    async def source_confirmed(self, build_id: int, revision: int) -> bool:
        confirmation = BuildSourceConfirmation
        statement = (
            select(confirmation.build_id)
            .join(Build, Build.id == confirmation.build_id)
            .where(
                Build.id == build_id,
                Build.submission_status == BuildStatus.APPROVED,
                Build.revision == revision,
                confirmation.revision == revision,
            )
        )
        return await self._active_session().scalar(statement) is not None

    async def confirm_source(self, build_id: int, revision: int, account_id: int) -> None:
        confirmation = BuildSourceConfirmation
        statement = insert(confirmation).values(build_id=build_id, revision=revision, account_id=account_id)
        await self._active_session().execute(
            statement.on_conflict_do_update(
                index_elements=[confirmation.build_id],
                set_={"revision": revision, "account_id": account_id, "confirmed_at": func.now()},
                where=confirmation.revision != revision,
            )
        )

    async def file_edit(
        self, draft_id: UUID, build_id: int, selection: EditFileSelection, *, author_account_id: int
    ) -> DraftFileEdit | None:
        return await BuildFileEditor(self._active_session).capture(
            draft_id, build_id, selection, author_account_id=author_account_id
        )

    async def lock_edit(self, draft_id: UUID) -> StoredDraft:
        session = self._active_session()
        await lock_uuid(session, draft_id, namespace=AdvisoryLockNamespace.SUBMISSION_DRAFT_LIFECYCLE)
        return _to_stored(await self._locked(session, draft_id))

    async def source_snapshots(self, build_id: int) -> tuple[MessageSnapshot, ...]:
        rows = await self._active_session().scalars(
            select(Message)
            .join(BuildSourceMessage, BuildSourceMessage.message_id == Message.id)
            .where(BuildSourceMessage.build_id == build_id, Message.deleted_at.is_(None))
            .order_by(BuildSourceMessage.position)
        )
        return tuple(
            MessageSnapshot(
                row.id,
                channel_id=row.channel_id,
                guild_id=row.guild_id,
                author_id=row.author_id,
                content=row.content,
                created_at=row.created_at,
            )
            for row in rows
        )

    async def finish_edit(self, draft_id: UUID, result: DraftEditResult, now: Instant) -> None:
        model = await self._locked(self._active_session(), draft_id)
        assert model.edit_source is not None
        model.edit_source = {
            **model.edit_source,
            "result": _EDIT_RESULT.dump_python(result, mode="json"),
        }
        model.status = DraftStatus.SUBMITTED
        model.revision += 1
        model.updated_at = now

    async def rebase_edit(
        self,
        draft_id: UUID,
        account_id: int,
        *,
        expected_revision: int,
        source: DraftEditSource,
        answers: Mapping[str, JSONValue],
        now: Instant,
    ) -> StoredDraft:
        session = self._active_session()
        model = await self._locked(session, draft_id)
        self._require_owner(model, account_id)
        if model.status not in {DraftStatus.EDITING, DraftStatus.NEEDS_ATTENTION}:
            raise DraftStateConflictError(model.status.value, operation="rebase")
        if model.revision != expected_revision:
            raise DraftRevisionConflictError(expected=expected_revision, current=model.revision)
        model.edit_source = _EDIT_SOURCE.dump_python(source, mode="json")
        model.answers = _json_object(answers)
        model.revision += 1
        model.preparation_issues = []
        model.updated_at = now
        return (await _with_related(session, (model,)))[0]

    @override
    async def get(self, draft_id: UUID) -> StoredDraft | None:
        session = self._active_session()
        model = await session.get(SubmissionDraft, draft_id)
        return (await _with_related(session, (model,)))[0] if model is not None else None

    @override
    async def replayed_change(
        self,
        draft_id: UUID,
        account_id: int,
        change: DraftChange,
        *,
        actor_account_id: int | None = None,
    ) -> AppliedDraftChange | None:
        session = self._active_session()
        row = (
            await session.execute(
                select(SubmissionDraft, SubmissionDraftChange)
                .join(SubmissionDraftChange, SubmissionDraftChange.draft_id == SubmissionDraft.id)
                .where(
                    SubmissionDraft.id == draft_id,
                    SubmissionDraft.owner_account_id == account_id,
                    SubmissionDraftChange.idempotency_key == change.idempotency_key,
                )
            )
        ).one_or_none()
        if row is None:
            return None
        _require_same_change(row[1], change, account_id if actor_account_id is None else actor_account_id)
        # Replay returns today's snapshot, not the snapshot when the edit was accepted.
        return AppliedDraftChange((await _with_related(session, (row[0],)))[0], replayed=True)

    @override
    async def apply_change(
        self,
        draft_id: UUID,
        account_id: int,
        change: DraftChange,
        *,
        updated_at: Instant,
        expires_at: Instant | None,
        actor_account_id: int | None = None,
    ) -> AppliedDraftChange:
        session = self._active_session()
        model = await self._locked(session, draft_id)
        self._require_owner(model, account_id)
        replay = await session.scalar(
            select(SubmissionDraftChange).where(
                SubmissionDraftChange.draft_id == draft_id,
                SubmissionDraftChange.idempotency_key == change.idempotency_key,
            )
        )
        if replay is not None:
            _require_same_change(replay, change, account_id if actor_account_id is None else actor_account_id)
            return AppliedDraftChange((await _with_related(session, (model,)))[0], replayed=True)

        candidate = _to_stored(model).snapshot.apply(change)
        model.revision = candidate.revision
        model.status = candidate.status
        model.preparation_issues = []
        model.preparation_retry_at = None
        model.source_issues = [
            issue
            for issue in model.source_issues
            if issue not in {operation.field_id for operation in change.operations}
        ]
        model.answers = _json_object(candidate.answers)
        model.updated_at = updated_at
        model.expires_at = expires_at
        session.add(
            SubmissionDraftChange(
                draft_id=draft_id,
                actor_account_id=account_id if actor_account_id is None else actor_account_id,
                base_revision=change.base_revision,
                resulting_revision=candidate.revision,
                client_instance_id=change.client_instance_id,
                idempotency_key=str(change.idempotency_key),
                operations=_operations_to_json(change.operations),
                applied_at=updated_at,
            )
        )
        return AppliedDraftChange((await _with_related(session, (model,)))[0])

    @override
    async def change_category(
        self,
        draft_id: UUID,
        category: str,
        answers: Mapping[str, JSONValue],
        *,
        source_issues: tuple[str, ...],
        base_revision: int,
        updated_at: Instant,
        expires_at: Instant | None,
        edit_source: DraftEditSource | None = None,
    ) -> StoredDraft:
        session = self._active_session()
        model = await self._locked(session, draft_id)
        moved = _to_stored(model).snapshot.recategorize(category, answers, base_revision=base_revision)
        model.category = moved.category
        model.answers = _json_object(moved.answers)
        if edit_source is not None:
            model.edit_source = _EDIT_SOURCE.dump_python(edit_source, mode="json")
        model.source_issues = list(source_issues)
        model.revision = moved.revision
        model.status = moved.status
        model.preparation_issues = []
        model.preparation_retry_at = None
        model.updated_at = updated_at
        model.expires_at = expires_at
        return (await _with_related(session, (model,)))[0]

    @override
    async def submitter_credit(self, account_id: int) -> Credit | None:
        session = self._active_session()
        creator = await session.scalar(select(Creator).where(Creator.account_id == account_id))
        if creator is None or creator.hidden:
            return None
        # The credit links to the account through an identity, preferably a Minecraft one.
        identities = sorted(
            await session.scalars(
                select(AccountIdentity).where(
                    AccountIdentity.account_id == account_id, AccountIdentity.is_public.is_(True)
                )
            ),
            key=lambda identity: (_CREDIT_PREFERENCE.index(identity.provider), identity.id),
        )
        if not identities:
            return None
        attributed = attributed_credits()
        aliases = await session.execute(
            select(attributed.c.name, func.count(func.distinct(attributed.c.build_id)))
            .where(attributed.c.account_id == account_id)
            .group_by(attributed.c.name)
        )
        name = account_name(
            creator.display_name,
            (CreditedNameCount(name, count) for name, count in aliases),
            ((Platform(item.provider), item.display_name) for item in identities if item.display_name),
        )
        if name is None:
            return None
        linked = identities[0]
        return Credit(who=ProviderIdentity(kind=CreditKind(linked.provider), name=name, subject=linked.subject))

    @override
    async def delete_owned(self, draft_id: UUID, account_id: int) -> bool:
        """Delete an editable owned draft behind the shared lifecycle fence."""
        session = self._active_session()
        await lock_uuid(session, draft_id, namespace=AdvisoryLockNamespace.SUBMISSION_DRAFT_LIFECYCLE)
        model = await session.scalar(select(SubmissionDraft).where(SubmissionDraft.id == draft_id).with_for_update())
        if model is None:
            return False
        self._require_owner(model, account_id)
        status = model.status
        if status not in {DraftStatus.EDITING, DraftStatus.NEEDS_ATTENTION}:
            raise DraftStateConflictError(status.value, operation="delete")
        await discard_draft(session, model)
        return True

    @override
    async def add_editor(self, draft_id: UUID, account_id: int, *, limit: int) -> StoredDraft:
        session = self._active_session()
        model = await self._locked(session, draft_id)
        current = (await _with_related(session, (model,)))[0]
        if account_id in current.editor_account_ids:
            return current
        if len(current.editor_account_ids) >= limit:
            raise DraftEditorLimitError(limit)
        await session.execute(
            insert(SubmissionDraftEditor).values(draft_id=draft_id, account_id=account_id).on_conflict_do_nothing()
        )
        return replace(current, editor_account_ids=current.editor_account_ids | {account_id})

    @override
    async def remove_editor(self, draft_id: UUID, account_id: int) -> StoredDraft:
        session = self._active_session()
        model = await self._locked(session, draft_id)
        await session.execute(
            delete(SubmissionDraftEditor).where(
                SubmissionDraftEditor.draft_id == draft_id, SubmissionDraftEditor.account_id == account_id
            )
        )
        return (await _with_related(session, (model,)))[0]

    @override
    async def expire_due(self, *, now: Instant, limit: int = 100) -> int:
        """Expire due drafts, remove unfinished finalization jobs, and discard unshared media jobs."""
        if not 1 <= limit <= 1_000:
            msg = "draft expiry limit must be between 1 and 1000"
            raise ValueError(msg)
        session = self._active_session()
        due = tuple(
            (
                await session.scalars(
                    select(SubmissionDraft.id)
                    .where(
                        SubmissionDraft.status.in_(_ACTIVE_STATUSES),
                        SubmissionDraft.expires_at <= now,
                    )
                    .order_by(SubmissionDraft.expires_at, SubmissionDraft.id)
                    .limit(limit)
                )
            ).all()
        )
        expired = 0
        for draft_id in due:
            await lock_uuid(session, draft_id, namespace=AdvisoryLockNamespace.SUBMISSION_DRAFT_LIFECYCLE)
            model = await session.scalar(
                select(SubmissionDraft).where(SubmissionDraft.id == draft_id).with_for_update()
            )
            if (
                model is None
                or model.status not in _ACTIVE_STATUSES
                or model.expires_at is None
                or model.expires_at > now
            ):
                continue
            await session.execute(
                delete(SubmissionFinalizationJob).where(
                    SubmissionFinalizationJob.draft_id == draft_id,
                    SubmissionFinalizationJob.status != "completed",
                )
            )
            await session.execute(
                update(SubmissionDraft)
                .where(SubmissionDraft.id == draft_id)
                .values(status=DraftStatus.EXPIRED, updated_at=now, preparation_retry_at=None)
            )
            await session.execute(
                update(MediaProcessingJobRecord)
                .where(
                    MediaProcessingJobRecord.upload_id.in_(
                        select(MediaUploadRecord.id).where(media_for_draft(draft_id), ~retained_elsewhere(draft_id))
                    ),
                    MediaProcessingJobRecord.status != MediaJobStatus.DISCARDED.value,
                )
                .values(
                    status=MediaJobStatus.DISCARDED,
                    claimed_at=None,
                    claim_token=None,
                    completed_at=None,
                    dead_at=None,
                    discarded_at=now,
                    last_error=None,
                )
            )
            expired += 1
        return expired

    @staticmethod
    async def _locked(session: AsyncSession, draft_id: UUID) -> SubmissionDraft:
        model = await session.scalar(select(SubmissionDraft).where(SubmissionDraft.id == draft_id).with_for_update())
        if model is None:
            raise DraftNotFoundError(draft_id)
        return model

    @staticmethod
    def _require_owner(model: SubmissionDraft, account_id: int) -> None:
        if model.owner_account_id != account_id:
            raise DraftAccessDeniedError


def _to_model(draft: StoredDraft) -> SubmissionDraft:
    snapshot = draft.snapshot
    return SubmissionDraft(
        id=snapshot.id,
        predecessor_id=draft.predecessor_id,
        iteration_note=draft.iteration_note,
        edit_source=_EDIT_SOURCE.dump_python(draft.edit_source, mode="json") if draft.edit_source else None,
        owner_account_id=snapshot.owner_account_id,
        schema_id=snapshot.schema_id,
        schema_revision=snapshot.schema_revision,
        category=snapshot.category,
        revision=snapshot.revision,
        status=snapshot.status,
        answers=_json_object(snapshot.answers),
        preparation_issues=encode_issues(draft.preparation_issues),
        preparation_retry_at=draft.preparation_retry_at,
        preparation_attempt=draft.preparation_attempt,
        inferred=draft.inferred,
        submission_actor_account_id=draft.submission_actor_account_id,
        origin=draft.origin,
        source_installation_id=draft.source_installation_id,
        source_messages=_SOURCE_MESSAGES.dump_python(draft.source_messages, mode="json"),
        source_files=SOURCE_FILES.dump_python(draft.source_files, mode="json"),
        source_issues=list(draft.source_issues),
        inference_run_id=draft.inference_run_id,
        created_at=draft.created_at,
        updated_at=draft.updated_at,
        expires_at=draft.expires_at,
    )


async def discard_draft(session: AsyncSession, model: SubmissionDraft) -> None:
    """Delete a draft the caller has locked, and stop processing media no other draft or build keeps."""
    # Retain artifact rows and object keys: normalized content is addressable by hash and may be shared,
    # so deleting it safely requires reference-aware garbage collection rather than a draft cascade.
    await session.execute(
        update(MediaProcessingJobRecord)
        .where(
            MediaProcessingJobRecord.upload_id.in_(
                select(MediaUploadRecord.id).where(media_for_draft(model.id), ~retained_elsewhere(model.id))
            ),
            MediaProcessingJobRecord.status != MediaJobStatus.DISCARDED.value,
        )
        .values(
            status=MediaJobStatus.DISCARDED,
            claimed_at=None,
            claim_token=None,
            completed_at=None,
            dead_at=None,
            discarded_at=func.now(),
            last_error=None,
        )
    )
    await session.delete(model)


async def _with_related(session: AsyncSession, models: Sequence[SubmissionDraft]) -> tuple[StoredDraft, ...]:
    """Convert drafts, loading their editors and whether each has a schematic."""
    editors: defaultdict[UUID, set[int]] = defaultdict(set)
    with_schematic: set[UUID] = set()
    if models:
        with_schematic.update(
            await session.scalars(
                select(DraftSchematicLink.draft_id).where(
                    DraftSchematicLink.draft_id.in_([model.id for model in models]),
                    DraftSchematicLink.discarded.is_(False),
                )
            )
        )
        rows = await session.execute(
            select(SubmissionDraftEditor.draft_id, SubmissionDraftEditor.account_id).where(
                SubmissionDraftEditor.draft_id.in_([model.id for model in models])
            )
        )
        for draft_id, account_id in rows:
            editors[draft_id].add(account_id)
    return tuple(
        replace(
            _to_stored(model),
            editor_account_ids=frozenset(editors[model.id]),
            has_schematic=model.id in with_schematic,
        )
        for model in models
    )


def _to_stored(model: SubmissionDraft) -> StoredDraft:
    """Convert a draft row alone; callers that need its editors or schematic use `_with_related`."""
    return StoredDraft(
        snapshot=DraftSnapshot(
            id=model.id,
            owner_account_id=model.owner_account_id,
            schema_id=model.schema_id,
            schema_revision=model.schema_revision,
            category=model.category,
            revision=model.revision,
            status=model.status,
            answers=cast(Mapping[str, JSONValue], model.answers),
        ),
        predecessor_id=model.predecessor_id,
        iteration_note=model.iteration_note,
        edit_source=_EDIT_SOURCE.validate_python(model.edit_source) if model.edit_source else None,
        origin=model.origin,
        created_at=model.created_at,
        updated_at=model.updated_at,
        expires_at=model.expires_at,
        source_installation_id=model.source_installation_id,
        source_messages=_SOURCE_MESSAGES.validate_python(model.source_messages),
        source_files=SOURCE_FILES.validate_python(model.source_files),
        source_issues=tuple(model.source_issues),
        inference_run_id=model.inference_run_id,
        preparation_issues=decode_issues(model.preparation_issues),
        preparation_retry_at=model.preparation_retry_at,
        preparation_attempt=model.preparation_attempt,
        inferred=model.inferred,
        submission_actor_account_id=model.submission_actor_account_id,
    )


def _json_object(value: Mapping[str, JSONValue]) -> dict[str, object]:
    return cast(dict[str, object], dict(value))


def _operations_to_json(operations: Sequence[FieldOperation]) -> list[dict[str, object]]:
    return [
        _FieldOperationJson.model_validate(operation).model_dump(
            mode="json", exclude={"value"} if operation.kind is FieldOperationKind.UNSET else None
        )
        for operation in operations
    ]


def _require_same_change(row: SubmissionDraftChange, change: DraftChange, actor_account_id: int) -> None:
    if (
        row.actor_account_id != actor_account_id
        or row.base_revision != change.base_revision
        or row.client_instance_id != change.client_instance_id
        or json.dumps(row.operations, sort_keys=True)
        != json.dumps(_operations_to_json(change.operations), sort_keys=True)
    ):
        raise OperationReuseError
