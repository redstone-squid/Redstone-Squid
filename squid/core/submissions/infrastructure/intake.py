"""Persistence for supplied attachments that have not yet reached a processor."""

from collections.abc import Callable
from dataclasses import replace
from uuid import UUID

from pydantic import TypeAdapter
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from squid.core.errors import ConflictError, NotFoundError, ValidationError
from squid.core.media.domain.jobs import MediaJobStatus
from squid.core.media.infrastructure.references import media_for_draft
from squid.core.media.models import MediaProcessingJobRecord, MediaUploadRecord
from squid.core.submissions.application.drafts import StoredDraft
from squid.core.submissions.application.intake import SuppliedAttachment, classify_supplied_file
from squid.core.submissions.domain import SubmissionAttentionIssue, SubmissionAttentionReason
from squid.core.submissions.domain.intake import IntakeStatus
from squid.core.submissions.domain.schematics import DraftSchematicState
from squid.core.submissions.domain.source_files import SubmissionSourceFile
from squid.core.submissions.infrastructure.finalization_repository import _locked_draft
from squid.core.submissions.infrastructure.schematics import _changed, _editable
from squid.core.submissions.models.entities import SubmissionDraft
from squid.core.submissions.models.intake import SubmissionSuppliedAttachment
from squid.core.submissions.models.schematics import DraftSchematicLink, DraftSchematicSource


class PostgresAttachmentIntake:
    """Keep failed or interrupted downloads visible to preparation and every draft renderer."""

    def __init__(self, active_session: Callable[[], AsyncSession]) -> None:
        self._active_session = active_session

    async def reserve(self, draft: StoredDraft, attachment: SuppliedAttachment) -> None:
        session = self._active_session()
        model = await _editable(session, draft)
        existing = await session.get(SubmissionSuppliedAttachment, (draft.snapshot.id, attachment.id))
        if existing is not None:
            if (existing.filename, existing.kind) != (attachment.filename, attachment.kind):
                message = "This source identifier already belongs to another supplied file."
                raise ConflictError(message)
            if existing.discarded:
                message = "Discarded source identifiers cannot be reused; supply a new file identifier."
                raise ConflictError(message)
            if existing.status is IntakeStatus.READY:
                return
            existing.status = IntakeStatus.PENDING
        else:
            retained = tuple(
                await session.scalars(
                    select(SubmissionSuppliedAttachment).where(
                        SubmissionSuppliedAttachment.draft_id == draft.snapshot.id,
                        SubmissionSuppliedAttachment.discarded.is_(False),
                    )
                )
            )
            if len(retained) >= 10:
                message = "A submission can retain at most ten supplied files."
                raise ValidationError(message)
            session.add(
                SubmissionSuppliedAttachment(
                    draft_id=draft.snapshot.id,
                    source_id=attachment.id,
                    filename=attachment.filename,
                    kind=attachment.kind,
                    status=IntakeStatus.PENDING,
                )
            )
        # Inferred source files already belong to the draft. Download and retry
        # only fill in processing metadata for that existing membership.
        inferred = any(str(source["id"]) == str(attachment.id) for source in model.source_files)
        if existing is None and not inferred:
            _changed(model)

    async def list(self, draft_id: UUID, *, for_update: bool = False) -> tuple[SuppliedAttachment, ...]:
        session = self._active_session()
        if for_update:
            # Registration takes the same draft lock before adding a processor reference.
            await _locked_draft(session, draft_id)
        return await self._attachments(session, draft_id)

    async def get(self, draft_id: UUID, source_id: UUID) -> SuppliedAttachment:
        attachments = await self._attachments(self._active_session(), draft_id, source_id)
        if not attachments:
            raise NotFoundError
        return attachments[0]

    async def _attachments(
        self, session: AsyncSession, draft_id: UUID, source_id: UUID | None = None
    ) -> tuple[SuppliedAttachment, ...]:
        query = select(SubmissionSuppliedAttachment).where(SubmissionSuppliedAttachment.draft_id == draft_id)
        if source_id is not None:
            query = query.where(SubmissionSuppliedAttachment.source_id == source_id)
        rows = await session.scalars(query.order_by(SubmissionSuppliedAttachment.source_id))
        retained = {
            row.source_id: SuppliedAttachment(
                row.source_id,
                row.filename,
                row.kind,
                IntakeStatus.DISCARDED if row.discarded else row.status,
                history_managed=row.history_managed,
            )
            for row in rows
        }
        draft = await session.get(SubmissionDraft, draft_id)
        if draft is not None:
            for source in TypeAdapter(tuple[SubmissionSourceFile, ...]).validate_python(draft.source_files):
                if source_id is not None and source.id != source_id:
                    continue
                actual = retained.get(source.id)
                retained[source.id] = SuppliedAttachment(
                    source.id,
                    source.filename,
                    classify_supplied_file(source.filename, source.content_type),
                    actual.status if actual is not None else IntakeStatus.PENDING,
                    source,
                    actual.history_managed if actual is not None else False,
                )
        # A processor can commit the supplied bytes before intake records READY.
        # Recover only registrations for this draft. A schematic reservation alone has no bytes.
        unresolved = [item for item in retained.values() if item.status in {IntakeStatus.PENDING, IntakeStatus.FAILED}]
        media_ids = [item.id for item in unresolved if item.kind in {"image", "video"}]
        if media_ids:
            registered = await session.execute(
                select(MediaUploadRecord.id, MediaUploadRecord.kind)
                .join(MediaProcessingJobRecord, MediaProcessingJobRecord.upload_id == MediaUploadRecord.id)
                .where(
                    MediaUploadRecord.id.in_(media_ids),
                    media_for_draft(draft_id),
                    MediaProcessingJobRecord.status != MediaJobStatus.DISCARDED,
                )
            )
            for source_id, kind in registered:
                if kind.value == retained[source_id].kind:
                    retained[source_id] = replace(retained[source_id], status=IntakeStatus.READY)
        schematic_ids = [item.id for item in unresolved if item.kind == "schematic"]
        if schematic_ids:
            uploaded = await session.scalars(
                select(DraftSchematicLink.source_id)
                .join(DraftSchematicSource, DraftSchematicSource.id == DraftSchematicLink.source_id)
                .where(
                    DraftSchematicLink.draft_id == draft_id,
                    DraftSchematicLink.source_id.in_(schematic_ids),
                    DraftSchematicLink.discarded.is_(False),
                    DraftSchematicSource.state.in_(
                        (DraftSchematicState.PENDING, DraftSchematicState.READY, DraftSchematicState.REJECTED)
                    ),
                )
            )
            for source_id in uploaded:
                retained[source_id] = replace(retained[source_id], status=IntakeStatus.READY)
        return tuple(retained.values())

    async def set_status(self, draft_id: UUID, source_id: UUID, status: IntakeStatus) -> None:
        """Update intake status without undoing a discard or replacing ready with failed."""
        session = self._active_session()
        draft = await _locked_draft(session, draft_id) if status is IntakeStatus.DISCARDED else None
        model = await session.scalar(
            select(SubmissionSuppliedAttachment)
            .where(
                SubmissionSuppliedAttachment.draft_id == draft_id,
                SubmissionSuppliedAttachment.source_id == source_id,
            )
            .with_for_update()
        )
        if model is None:
            raise NotFoundError
        if status is IntakeStatus.DISCARDED:
            if not model.discarded:
                model.discarded = True
                assert draft is not None
                _changed(draft)
            return
        if status is IntakeStatus.FAILED and model.status is IntakeStatus.READY:
            return
        model.status = status

    async def issues_for_draft(self, draft_id: UUID) -> tuple[SubmissionAttentionIssue, ...]:
        unresolved = [
            item for item in await self.list(draft_id) if item.status in {IntakeStatus.PENDING, IntakeStatus.FAILED}
        ]
        session = self._active_session()
        draft = await session.get(SubmissionDraft, draft_id)
        issues = (
            tuple(
                SubmissionAttentionIssue(field, SubmissionAttentionReason.WRONG_TYPE) for field in draft.source_issues
            )
            if draft is not None
            else ()
        )
        return issues + (
            (SubmissionAttentionIssue("attachments", SubmissionAttentionReason.MEDIA_REJECTED),) if unresolved else ()
        )
