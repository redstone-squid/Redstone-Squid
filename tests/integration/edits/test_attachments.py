"""Undoing attachment edits restores files, which open drafts keep until they end."""

from functools import partial
from uuid import uuid4

import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from whenever import Instant

from squid.bootstrap.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.actors import ActingContext, UserActor
from squid.core.builds.form import CheckedInFormManifestRegistry
from squid.core.edits.application import EditExecutor
from squid.core.edits.domain import EditCommand, LatestRevision, Revision, RevisionConflictError
from squid.core.errors import ConflictError, NotFoundError
from squid.core.media.application.jobs import MediaUploadMetadata
from squid.core.media.domain import MediaKind, MediaLimits
from squid.core.media.domain.jobs import MediaJobStatus
from squid.core.media.models import MediaProcessingJobRecord
from squid.core.schematics.application import IngestedSchematic
from squid.core.submissions.application.attachment_edits import (
    DRAFT_ATTACHMENTS,
    AttachmentValues,
    DraftAttachmentsEdit,
    FileMembership,
)
from squid.core.submissions.application.attachment_uploads import DraftAttachmentUploads
from squid.core.submissions.application.drafts import SubmissionDraftService
from squid.core.submissions.application.edits import draft_target
from squid.core.submissions.application.intake import SuppliedAttachment
from squid.core.submissions.domain import DraftStatus
from squid.core.submissions.domain.intake import IntakeStatus
from squid.core.submissions.domain.schematics import DraftSchematic, DraftSchematicState
from squid.core.submissions.models.entities import SubmissionDraft
from squid.core.submissions.models.schematics import DraftSchematicSource
from tests.integration.media.test_jobs_repository import enqueue_upload
from tests.integration.submissions.test_schematics import create_draft, reload
from tests.support.database import TEST_WORKER, acting_as
from tests.support.submission_targets import seed_account_and_version
from tests.unit.schematics.fakes import make_analysis


@pytest.mark.parametrize("latest", [False, True])
async def test_schematic_removal_restores_analysis_and_primary_until_the_draft_ends(
    latest: bool,
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    sessions = migrated_session_factory
    owner = await seed_account_and_version(sessions)
    actor = UserActor(account_id=owner)
    draft = await create_draft(sessions, owner)
    factory = partial(SqlAlchemyUnitOfWork, sessions, TEST_WORKER)
    service = SubmissionDraftService(CheckedInFormManifestRegistry(), uow_factory=factory, actor=TEST_WORKER.effective)
    executor = EditExecutor(
        acting_as(factory, ActingContext.direct(actor)), {DRAFT_ATTACHMENTS: DraftAttachmentsEdit(service)}
    )
    first = DraftSchematic(uuid4(), "first.schem", "a" * 64, 3, DraftSchematicState.UPLOADING)
    second = DraftSchematic(uuid4(), "second.schem", "b" * 64, 3, DraftSchematicState.UPLOADING)
    for source in (first, second):
        draft = await reload(sessions, draft)
        async with factory() as uow:
            await uow.draft_schematics.register(draft, source, owner)
            await uow.draft_schematics.finish_upload(source.id, succeeded=True)
            assert source.sha256 is not None
            await uow.draft_schematics.finish_analysis(
                source, IngestedSchematic(source.sha256, make_analysis(sha256=source.sha256))
            )
            await uow.commit()
    draft = await reload(sessions, draft)
    selected = await executor.execute(
        EditCommand(
            DRAFT_ATTACHMENTS,
            (
                LatestRevision(draft_target(draft.snapshot.id))
                if latest
                else Revision(draft_target(draft.snapshot.id), draft.snapshot.revision),
            ),
            AttachmentValues(primary=first.id, select_primary=True).edit_values(),
        )
    )
    removed = await executor.execute(
        EditCommand(
            DRAFT_ATTACHMENTS,
            selected.outcome.revisions,
            AttachmentValues(files=(FileMembership(source_id=first.id, present=False),)).edit_values(),
        )
    )
    assert removed.receipt is not None
    async with factory() as uow:
        files = await uow.draft_schematics.list(draft.snapshot.id)
        assert next(item for item in files if item.id == first.id).discarded
        assert next(item for item in files if item.id == second.id).primary
    async with sessions.begin() as session:
        await session.execute(update(DraftSchematicSource).values(updated_at=Instant.now().subtract(hours=1)))
    async with factory() as uow:
        assert await uow.draft_schematics.cleanup_candidates(limit=10) == ()
    undone = await executor.execute(removed.receipt.undo(removed.outcome.revisions))
    assert undone.receipt is not None
    async with factory() as uow:
        restored = next(item for item in await uow.draft_schematics.list(draft.snapshot.id) if item.id == first.id)
        assert restored.state is DraftSchematicState.READY
        assert restored.primary
        assert not restored.discarded
    with pytest.raises(RevisionConflictError):
        await executor.execute(removed.receipt.undo(removed.outcome.revisions))
    redone = await executor.execute(removed.receipt.redo(undone.outcome.revisions))
    assert redone.receipt is not None
    async with sessions.begin() as session:
        await session.execute(update(SubmissionDraft).values(status=DraftStatus.SUBMITTED))
    async with factory() as uow:
        assert await uow.draft_schematics.cleanup_candidates(limit=10) == (first.id,)
        await uow.commit()
    with pytest.raises(ConflictError):
        await executor.execute(redone.receipt.undo(redone.outcome.revisions))


async def test_media_removal_preserves_job_and_hidden_intake_completion(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    sessions = migrated_session_factory
    owner = await seed_account_and_version(sessions)
    actor = UserActor(account_id=owner)
    draft = await create_draft(sessions, owner)
    factory = partial(SqlAlchemyUnitOfWork, sessions, TEST_WORKER)
    service = SubmissionDraftService(CheckedInFormManifestRegistry(), uow_factory=factory, actor=TEST_WORKER.effective)
    executor = EditExecutor(
        acting_as(factory, ActingContext.direct(actor)), {DRAFT_ATTACHMENTS: DraftAttachmentsEdit(service)}
    )
    source = uuid4()
    async with factory() as uow:
        await uow.attachment_intake.reserve(
            draft, SuppliedAttachment(source, "image.png", "image", IntakeStatus.PENDING)
        )
        await uow.commit()
    draft = await reload(sessions, draft)
    async with factory() as uow:
        await enqueue_upload(
            uow,
            MediaUploadMetadata(source, draft.snapshot.id, MediaKind.IMAGE, "image/png", 10, "a" * 64, "raw/image"),
            MediaLimits(),
        )
        await uow.commit()
    removed = await executor.execute(
        EditCommand(
            DRAFT_ATTACHMENTS,
            (Revision(draft_target(draft.snapshot.id), draft.snapshot.revision),),
            AttachmentValues(files=(FileMembership(source_id=source, present=False),)).edit_values(),
        )
    )
    assert removed.receipt is not None
    async with factory() as uow:
        await uow.attachment_intake.set_status(draft.snapshot.id, source, IntakeStatus.READY)
        assert await uow.media_jobs.terminal_sources(limit=10) == ()
        await uow.commit()
    undone = await executor.execute(removed.receipt.undo(removed.outcome.revisions))
    assert undone.receipt is not None
    async with factory() as uow:
        assert (await uow.attachment_intake.list(draft.snapshot.id))[0].status is IntakeStatus.READY
        assert (await uow.media_jobs.list_for_draft(draft.snapshot.id))[0].status is MediaJobStatus.PENDING
    redone = await executor.execute(removed.receipt.redo(undone.outcome.revisions))
    assert redone.receipt is not None
    async with sessions.begin() as session:
        await session.execute(update(SubmissionDraft).values(status=DraftStatus.SUBMITTED))
    async with factory() as uow:
        assert len(await uow.media_jobs.terminal_sources(limit=10)) == 1
        await uow.commit()
    async with sessions() as session:
        assert (
            await session.scalar(
                select(MediaProcessingJobRecord.status).where(MediaProcessingJobRecord.upload_id == source)
            )
            is MediaJobStatus.DISCARDED
        )
    with pytest.raises(ConflictError):
        await executor.execute(redone.receipt.undo(redone.outcome.revisions))


async def test_staged_replacement_commits_once_and_redo_reuses_sources(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    sessions = migrated_session_factory
    owner = await seed_account_and_version(sessions)
    actor = UserActor(account_id=owner)
    draft = await create_draft(sessions, owner)
    factory = partial(SqlAlchemyUnitOfWork, sessions, TEST_WORKER)
    service = SubmissionDraftService(CheckedInFormManifestRegistry(), uow_factory=factory, actor=TEST_WORKER.effective)
    uploads = DraftAttachmentUploads(service, factory, actor=actor)
    executor = EditExecutor(
        acting_as(factory, ActingContext.direct(actor)), {DRAFT_ATTACHMENTS: DraftAttachmentsEdit(service)}
    )
    original = DraftSchematic(uuid4(), "old.schem", "a" * 64, 3, DraftSchematicState.UPLOADING)
    async with factory() as uow:
        await uow.draft_schematics.register(draft, original, owner)
        await uow.commit()
    draft = await reload(sessions, draft)
    replacement = FileMembership(source_id=uuid4(), present=True, filename="new.schem", kind="schematic")
    command = await uploads.stage_replacement(draft.snapshot.id, original.id, replacement.source_id, "new.schem", None)
    source = DraftSchematic(replacement.source_id, "new.schem", "b" * 64, 3, DraftSchematicState.UPLOADING)
    async with factory() as uow:
        hidden = await uow.draft_schematics.register(draft, source, owner)
        assert hidden.discarded
        await uow.draft_schematics.finish_upload(source.id, succeeded=True)
        await uow.draft_schematics.finish_analysis(source, IngestedSchematic("b" * 64, make_analysis(sha256="b" * 64)))
        await uow.attachment_intake.set_status(draft.snapshot.id, source.id, IntakeStatus.READY)
        await uow.commit()
    assert (await reload(sessions, draft)).snapshot.revision == draft.snapshot.revision
    result = await executor.execute(command)
    assert result.receipt is not None
    assert result.outcome.revisions[0].value == draft.snapshot.revision + 1
    undone = await executor.execute(result.receipt.undo(result.outcome.revisions))
    assert undone.receipt is not None
    async with factory() as uow:
        sources = await uow.draft_schematics.list(draft.snapshot.id)
        assert next(item for item in sources if item.id == original.id).primary
        assert next(item for item in sources if item.id == replacement.source_id).discarded
    await executor.execute(result.receipt.redo(undone.outcome.revisions))
    async with factory() as uow:
        restored = next(
            item for item in await uow.draft_schematics.list(draft.snapshot.id) if item.id == replacement.source_id
        )
        assert restored.state is DraftSchematicState.READY
        assert restored.primary
        assert not restored.discarded


async def test_staged_files_stay_hidden_until_a_membership_edit_accepts_them(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    sessions = migrated_session_factory
    owner = await seed_account_and_version(sessions)
    actor = UserActor(account_id=owner)
    draft = await create_draft(sessions, owner)
    factory = partial(SqlAlchemyUnitOfWork, sessions, TEST_WORKER)
    service = SubmissionDraftService(CheckedInFormManifestRegistry(), uow_factory=factory, actor=TEST_WORKER.effective)
    uploads = DraftAttachmentUploads(service, factory, actor=actor)
    replacement = FileMembership(source_id=uuid4(), present=True, filename="failed.png", kind="image")
    await uploads.stage(draft.snapshot.id, draft.snapshot.revision, (replacement,))
    assert (await reload(sessions, draft)).snapshot.revision == draft.snapshot.revision
    async with factory() as uow:
        assert (await uow.attachment_intake.list(draft.snapshot.id))[0].status is IntakeStatus.DISCARDED


async def test_media_writers_without_intake_still_advance_the_draft_revision(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    sessions = migrated_session_factory
    owner = await seed_account_and_version(sessions)
    draft = await create_draft(sessions, owner)
    factory = partial(SqlAlchemyUnitOfWork, sessions, TEST_WORKER)
    source = uuid4()
    async with factory() as uow:
        await enqueue_upload(
            uow,
            MediaUploadMetadata(source, draft.snapshot.id, MediaKind.IMAGE, "image/png", 10, "a" * 64, "raw/direct"),
            MediaLimits(),
        )
        await uow.commit()
    assert (await reload(sessions, draft)).snapshot.revision == draft.snapshot.revision + 1
    async with factory() as uow:
        assert await uow.media_jobs.discard(draft.snapshot.id, source)
        await uow.commit()
    assert (await reload(sessions, draft)).snapshot.revision == draft.snapshot.revision + 2
    async with factory() as uow:
        assert await uow.media_jobs.discard(draft.snapshot.id, source)
        await uow.commit()
    assert (await reload(sessions, draft)).snapshot.revision == draft.snapshot.revision + 2


async def test_full_draft_can_replace_one_source_without_exposing_an_eleventh(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    sessions = migrated_session_factory
    owner = await seed_account_and_version(sessions)
    actor = UserActor(account_id=owner)
    draft = await create_draft(sessions, owner)
    factory = partial(SqlAlchemyUnitOfWork, sessions, TEST_WORKER)
    service = SubmissionDraftService(CheckedInFormManifestRegistry(), uow_factory=factory, actor=actor)
    uploads = DraftAttachmentUploads(service, factory, actor=actor)
    executor = EditExecutor(
        acting_as(factory, ActingContext.direct(actor)), {DRAFT_ATTACHMENTS: DraftAttachmentsEdit(service)}
    )
    sources = [SuppliedAttachment(uuid4(), "image.png", "image", IntakeStatus.PENDING) for _ in range(10)]
    for source in sources:
        async with factory() as uow:
            await uow.attachment_intake.reserve(await reload(sessions, draft), source)
            await uow.commit()
    draft_id, original, replacement = draft.snapshot.id, sources[0].id, uuid4()
    with pytest.raises(NotFoundError):
        await uploads.stage_replacement(draft_id, uuid4(), replacement, "new.png", "image/png")
    async with factory() as uow:
        assert len(await uow.attachment_intake.list(draft_id)) == 10
    command = await uploads.stage_replacement(draft_id, original, replacement, "new.png", "image/png")
    async with factory() as uow:
        assert (await uow.attachment_intake.get(draft_id, replacement)).status is IntakeStatus.DISCARDED
        await uow.attachment_intake.set_status(draft_id, replacement, IntakeStatus.READY)
        await uow.commit()
    await executor.execute(command)
    with pytest.raises(ConflictError):
        await uploads.stage_replacement(draft_id, original, replacement, "new.png", "image/png")
    with pytest.raises(ConflictError):
        await uploads.stage_replacement(draft_id, sources[1].id, replacement, "new.png", "image/png")
    async with factory() as uow:
        files = await uow.attachment_intake.list(draft_id)
        assert {file.id for file in files if file.status is not IntakeStatus.DISCARDED} == {
            replacement,
            *(item.id for item in sources[1:]),
        }
