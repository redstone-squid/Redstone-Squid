"""Track every supplied file before downloading or processing it."""

import mimetypes
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol
from uuid import UUID

import anyio

from squid.core.actors import Actor, WorkerActor
from squid.core.builds.form import SubmissionOrigin
from squid.core.errors import ConflictError, NotFoundError, ValidationError
from squid.core.media.application.jobs import (
    MediaDraftUploadAuthorization,
    MediaProcessingJobService,
    MediaUnitOfWork,
    StagedMediaUploadSubmission,
)
from squid.core.media.domain import MediaKind
from squid.core.media.domain.jobs import MediaJobStatus
from squid.core.schematics.domain.formats import SCHEMATIC_EXTENSIONS
from squid.core.schematics.domain.models import SCHEMATIC_FILE_SCHEMA_MAX_BYTES
from squid.core.submissions.application.drafts import StoredDraft, SubmissionDraftService
from squid.core.submissions.application.schematics import DraftSchematicService, DraftSchematicUnitOfWork
from squid.core.submissions.domain import SubmissionAttentionIssue
from squid.core.submissions.domain.intake import IntakeStatus
from squid.core.submissions.domain.schematics import DraftSchematicState
from squid.core.submissions.domain.source_files import SubmissionSourceFile
from squid.core.unit_of_work import UnitOfWorkFactory

_ONE_BUILD_ONLY = frozenset({"completion_date", "completion", "completion_evidence"})
_SHAREABLE_SCHEMATICS = frozenset({DraftSchematicState.PENDING, DraftSchematicState.READY})
_SHAREABLE_MEDIA = frozenset({MediaJobStatus.PENDING, MediaJobStatus.CLAIMED, MediaJobStatus.COMPLETED})


@dataclass(frozen=True, slots=True)
class SuppliedAttachment:
    """One supplied file whose failure or omission requires explicit resolution."""

    id: UUID
    filename: str
    kind: str
    status: IntakeStatus
    source: SubmissionSourceFile | None = None
    history_managed: bool = False


class AttachmentIntakeRepository(Protocol):
    """Persist intake intent independently of the eventual processor."""

    async def issues_for_draft(self, draft_id: UUID) -> tuple[SubmissionAttentionIssue, ...]: ...
    async def reserve(self, draft: StoredDraft, attachment: SuppliedAttachment) -> None: ...
    async def get(self, draft_id: UUID, source_id: UUID) -> SuppliedAttachment: ...
    async def list(self, draft_id: UUID, *, for_update: bool = False) -> tuple[SuppliedAttachment, ...]: ...
    async def set_status(self, draft_id: UUID, source_id: UUID, status: IntakeStatus) -> None: ...


class SubmissionAttachmentIntake:
    """Track files supplied with a submission until registered or explicitly discarded.

    Reserve a file before downloading it, then register the downloaded bytes
    with the media or schematic service. A failed download remains on the draft
    and blocks submission, so the user can retry or discard it. READY here means
    registration succeeded; artifact readiness checks subsequent processing.
    """

    def __init__(
        self,
        drafts: SubmissionDraftService,
        schematics: DraftSchematicService,
        media: MediaProcessingJobService | None,
        *,
        uow_factory: UnitOfWorkFactory[AttachmentIntakeUnitOfWork],
        actor: Actor,
    ) -> None:
        self._actor = actor
        self._drafts = drafts
        self._uow_factory = uow_factory
        self._schematics = schematics
        self._media = media

    def max_file_bytes(self, filename: str, content_type: str | None) -> int:
        """Return the download limit for the processor selected by the file metadata."""
        kind = classify_supplied_file(filename, content_type)
        if kind == "schematic":
            return self._schematics.max_bytes
        if kind in {"image", "video"} and self._media is not None:
            return self._media.limits.max_file_bytes(MediaKind(kind))
        return SCHEMATIC_FILE_SCHEMA_MAX_BYTES

    async def reserve(
        self, draft_id: UUID, source_id: UUID, filename: str, content_type: str | None
    ) -> SuppliedAttachment:
        """Record the supplied file before the client adapter downloads it."""
        actor = self._actor
        async with self._uow_factory() as uow:
            if source_id.int == 0 or not filename.strip() or len(filename) > 255:
                message = "A supplied attachment needs a valid identifier and filename."
                raise ValidationError(message)
            kind = classify_supplied_file(filename, content_type)
            attachment = SuppliedAttachment(source_id, filename, kind, IntakeStatus.PENDING)
            await uow.attachment_intake.reserve(await self._drafts.get_accessible_in(uow, draft_id, actor), attachment)
            await uow.commit()
            return attachment

    async def register_file(self, draft_id: UUID, source_id: UUID, path: Path, content_type: str | None) -> None:
        """Pass downloaded bytes to the media or schematic service and record the outcome."""
        actor = self._actor
        async with self._uow_factory() as uow:
            draft = await self._drafts.get_accessible_in(uow, draft_id, actor)
            attachment = await uow.attachment_intake.get(draft_id, source_id)
        if attachment.status is IntakeStatus.DISCARDED and not attachment.history_managed:
            message = "This supplied file was discarded; supply a new file identifier."
            raise ConflictError(message)
        if content_type in {None, "application/octet-stream"}:
            content_type = mimetypes.guess_type(attachment.filename)[0]
        try:
            await self._register(draft, attachment, path, content_type)
        except Exception:
            await self._set_status(draft_id, source_id, IntakeStatus.FAILED)
            raise
        await self._set_status(draft_id, source_id, IntakeStatus.READY)

    async def _register(
        self,
        draft: StoredDraft,
        attachment: SuppliedAttachment,
        path: Path,
        content_type: str | None,
    ) -> None:
        if attachment.kind == "schematic":
            if path.stat().st_size > self._schematics.max_bytes:
                message = "Schematic exceeds the upload limit."
                raise ValidationError(message)
            await self._schematics.upload(
                draft.snapshot.id,
                filename=attachment.filename,
                data=await anyio.to_thread.run_sync(path.read_bytes),
                upload_id=attachment.id,
            )
        elif attachment.kind in {"image", "video"} and self._media is not None:
            existing = await self._media.get(attachment.id)
            if existing is not None and existing.upload.draft_id != draft.snapshot.id:
                source = existing.upload.draft_id
                if source is None or not await self._media.attach(source, draft.snapshot.id, attachment.id):
                    message = "This shared file is no longer available; upload a replacement."
                    raise ConflictError(message)
                return
            await self._media.submit_staged(
                StagedMediaUploadSubmission(
                    draft_id=draft.snapshot.id,
                    kind=MediaKind(attachment.kind),
                    source_path=path,
                    source_content_type=content_type
                    or mimetypes.guess_type(attachment.filename)[0]
                    or "application/octet-stream",
                    upload_id=attachment.id,
                ),
                authorization=MediaDraftUploadAuthorization(
                    owner_account_id=draft.snapshot.owner_account_id, draft_revision=draft.snapshot.revision
                ),
            )
        else:
            message = "This file type cannot currently be processed; retry or explicitly discard it."
            raise ValidationError(message)

    async def duplicate(
        self, draft_id: UUID, *, client_capabilities: frozenset[str], locale: str | None
    ) -> StoredDraft:
        """Copy the actor's own draft into a new one that shares its files.

        The copy keeps every answer but when the build was finished and the evidence for it, which
        belong to one build. It starts without editors. Files still downloading or that failed
        stay behind. An edit draft cannot be copied, since a build has one per account.
        """
        source = await self._drafts.get_owned(draft_id)
        if source.edit_source is not None:
            message = "An edit of a published build cannot be duplicated."
            raise ValidationError(message)
        snapshot = source.snapshot
        composed = await self._drafts.compose(
            owner_account_id=snapshot.owner_account_id,
            category=snapshot.category,
            origin=SubmissionOrigin.WEB,
            client_capabilities=client_capabilities,
            locale=locale,
            initial_answers={key: value for key, value in snapshot.answers.items() if key not in _ONE_BUILD_ONLY},
            predecessor_id=source.predecessor_id,
            iteration_note=source.iteration_note,
        )
        copy_id = composed.snapshot.id
        async with self._uow_factory() as uow:
            await self._drafts.create_in(uow, composed)
            schematics = [
                item
                for item in await uow.draft_schematics.list(draft_id)
                if not item.discarded and item.state in _SHAREABLE_SCHEMATICS
            ]
            for item in schematics:
                # Every attached file advances the copy's revision.
                copy = await self._drafts.get_accessible_in(uow, copy_id, self._actor)
                await uow.draft_schematics.attach(source, copy, item.id)
            if (primary := next((item for item in schematics if item.primary), None)) is not None:
                copy = await self._drafts.get_accessible_in(uow, copy_id, self._actor)
                await uow.draft_schematics.select_primary(copy, primary.id)
            if self._media is not None:
                for upload in await uow.media_jobs.list_for_draft(draft_id):
                    if upload.status in _SHAREABLE_MEDIA:
                        await uow.media_jobs.attach(draft_id, copy_id, upload.upload.id, self._media.limits)
            copy = await self._drafts.get_accessible_in(uow, copy_id, self._actor)
            await uow.commit()
            return copy

    async def fail(self, draft_id: UUID, source_id: UUID) -> None:
        """Retain a download failure for explicit retry or discard."""
        actor = self._actor
        async with self._uow_factory() as uow:
            await self._drafts.get_accessible_in(uow, draft_id, actor)
            await uow.attachment_intake.set_status(draft_id, source_id, IntakeStatus.FAILED)
            await uow.commit()

    async def get(self, draft_id: UUID, source_id: UUID) -> SuppliedAttachment:
        async with self._uow_factory() as uow:
            await self._drafts.get_accessible_in(uow, draft_id, self._actor)
            return await uow.attachment_intake.get(draft_id, source_id)

    async def list(self, draft_id: UUID) -> tuple[SuppliedAttachment, ...]:
        actor = self._actor
        async with self._uow_factory() as uow:
            await self._drafts.get_accessible_in(uow, draft_id, actor)
            return await uow.attachment_intake.list(draft_id)

    async def discard(self, draft_id: UUID, source_id: UUID) -> None:
        """Discard the supplied-file requirement and its processor reference together."""
        async with self._uow_factory() as uow:
            files = await uow.attachment_intake.list(draft_id, for_update=True)
            draft = await self._drafts.get_accessible_in(uow, draft_id, self._actor)
            attachment = next((item for item in files if item.id == source_id), None)
            if attachment is None:
                raise NotFoundError
            if attachment.status is IntakeStatus.DISCARDED:
                return
            if attachment.source is not None:
                await uow.attachment_intake.reserve(draft, attachment)
            if attachment.kind == "schematic":
                if any(item.id == source_id for item in await uow.draft_schematics.list(draft_id)):
                    await uow.draft_schematics.discard(draft, source_id)
            elif attachment.kind in {"image", "video"}:
                await uow.media_jobs.discard(draft_id, source_id)
            await uow.attachment_intake.set_status(draft_id, source_id, IntakeStatus.DISCARDED)
            await uow.commit()

    async def _set_status(self, draft_id: UUID, source_id: UUID, status: IntakeStatus) -> None:
        async with self._uow_factory() as uow:
            await uow.attachment_intake.set_status(draft_id, source_id, status)
            await uow.commit()

    async def issues_for_draft(self, draft_id: UUID) -> tuple[SubmissionAttentionIssue, ...]:
        """Read unresolved attachment requirements for submission preparation."""
        async with self._uow_factory() as uow:
            if not isinstance(self._actor, WorkerActor):
                await self._drafts.get_accessible_in(uow, draft_id, self._actor)
            return await uow.attachment_intake.issues_for_draft(draft_id)


class AttachmentIntakeUnitOfWork(DraftSchematicUnitOfWork, MediaUnitOfWork, Protocol):
    @property
    def attachment_intake(self) -> AttachmentIntakeRepository: ...


def classify_supplied_file(filename: str, content_type: str | None) -> str:
    """Classify supplied-file intent without treating the filename as verified content."""
    suffix = Path(filename.lower()).suffix
    mime = (
        content_type
        # The explicit None check lets type checkers narrow the result to str.
        if content_type is not None and content_type != "application/octet-stream"
        else mimetypes.guess_type(filename)[0] or ""
    )
    return (
        "schematic"
        if suffix in SCHEMATIC_EXTENSIONS
        else "image"
        if mime.startswith("image/")
        else "video"
        if mime.startswith("video/")
        else "unknown"
    )
