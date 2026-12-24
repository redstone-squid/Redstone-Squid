"""Supplied-file intent survives failed downloads and draft corrections."""

from functools import partial
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from squid.bootstrap.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.actors import UserActor
from squid.core.builds.form import CheckedInFormManifestRegistry, build_submission_manifest
from squid.core.errors import ConflictError, NotFoundError
from squid.core.media.application.jobs import MediaProcessingJobService
from squid.core.media.domain import MediaLimits
from squid.core.media.domain.jobs import MediaJobStatus
from squid.core.submissions.application.drafts import SubmissionDraftService
from squid.core.submissions.application.intake import SubmissionAttachmentIntake, SuppliedAttachment
from squid.core.submissions.application.schematics import DraftSchematicService
from squid.core.submissions.domain import DraftChange, DraftChangeKey, FieldOperation, FieldOperationKind
from squid.core.submissions.domain.intake import IntakeStatus
from squid.core.submissions.domain.schematics import DraftSchematic, DraftSchematicState
from squid.core.submissions.infrastructure.intake import PostgresAttachmentIntake
from tests.integration.media.test_jobs_repository import enqueue_upload, upload
from tests.integration.submissions.test_schematics import create_draft, reload
from tests.support.database import TEST_WORKER
from tests.support.submission_targets import seed_account_and_version
from tests.support.unit_of_work import transact


async def test_interrupted_download_blocks_submission_until_explicit_resolution(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    sessions = migrated_session_factory
    owner = await seed_account_and_version(sessions)
    draft = await create_draft(sessions, owner)
    intake = partial(SqlAlchemyUnitOfWork, sessions, TEST_WORKER)
    source = SuppliedAttachment(uuid4(), "design.schem", "schematic", IntakeStatus.PENDING)
    await transact(intake, lambda uow: uow.attachment_intake.reserve(draft, source), commit=True)
    assert await transact(intake, lambda uow: uow.attachment_intake.issues_for_draft(draft.snapshot.id))
    await transact(
        intake,
        lambda uow: uow.attachment_intake.set_status(draft.snapshot.id, source.id, IntakeStatus.FAILED),
        commit=True,
    )
    assert await transact(intake, lambda uow: uow.attachment_intake.issues_for_draft(draft.snapshot.id))
    await transact(
        intake,
        lambda uow: uow.attachment_intake.set_status(draft.snapshot.id, source.id, IntakeStatus.DISCARDED),
        commit=True,
    )
    assert await transact(intake, lambda uow: uow.attachment_intake.issues_for_draft(draft.snapshot.id)) == ()
    await transact(
        intake,
        lambda uow: uow.attachment_intake.set_status(draft.snapshot.id, source.id, IntakeStatus.READY),
        commit=True,
    )
    assert (await transact(intake, lambda uow: uow.attachment_intake.list(draft.snapshot.id)))[
        0
    ].status is IntakeStatus.DISCARDED
    current = await reload(sessions, draft)
    with pytest.raises(ConflictError):
        await transact(
            intake,
            lambda uow: uow.attachment_intake.reserve(current, source),
            commit=True,
        )


async def test_registration_resolves_intake_and_late_failure_does_not_downgrade_it(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    sessions = migrated_session_factory
    owner = await seed_account_and_version(sessions)
    draft = await create_draft(sessions, owner)
    intake = partial(SqlAlchemyUnitOfWork, sessions, TEST_WORKER)
    source = SuppliedAttachment(uuid4(), "image.png", "image", IntakeStatus.PENDING)
    await transact(intake, lambda uow: uow.attachment_intake.reserve(draft, source), commit=True)
    current = await reload(sessions, draft)
    assert current.snapshot.revision == draft.snapshot.revision + 1
    await transact(
        intake,
        lambda uow: uow.attachment_intake.set_status(draft.snapshot.id, source.id, IntakeStatus.READY),
        commit=True,
    )
    await transact(
        intake,
        lambda uow: uow.attachment_intake.set_status(draft.snapshot.id, source.id, IntakeStatus.FAILED),
        commit=True,
    )
    assert await transact(intake, lambda uow: uow.attachment_intake.issues_for_draft(draft.snapshot.id)) == ()
    await transact(intake, lambda uow: uow.attachment_intake.reserve(current, source), commit=True)
    assert (await reload(sessions, draft)).snapshot.revision == current.snapshot.revision
    with pytest.raises(ConflictError):
        await transact(
            intake,
            lambda uow: uow.attachment_intake.reserve(
                current, SuppliedAttachment(source.id, "different.png", "image", IntakeStatus.PENDING)
            ),
            commit=True,
        )


async def test_source_manifest_blocks_even_if_process_dies_before_reserving_downloads(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    from dataclasses import replace

    from squid.core.submissions.domain.source_files import SubmissionSourceFile

    sessions = migrated_session_factory
    owner = await seed_account_and_version(sessions)
    initial = await create_draft(sessions, owner)
    source = SubmissionSourceFile(uuid4(), "image.png", "image/png", "https://cdn.discordapp.com/source.png", 4)
    draft = replace(initial, snapshot=replace(initial.snapshot, id=uuid4()), source_files=(source,))
    await transact(
        partial(SqlAlchemyUnitOfWork, sessions, TEST_WORKER),
        lambda uow: uow.submission_drafts.create(draft),
        commit=True,
    )
    intake = partial(SqlAlchemyUnitOfWork, sessions, TEST_WORKER)
    assert await transact(intake, lambda uow: uow.attachment_intake.issues_for_draft(draft.snapshot.id))
    pending = (await transact(intake, lambda uow: uow.attachment_intake.list(draft.snapshot.id)))[0]
    assert await transact(intake, lambda uow: uow.attachment_intake.get(draft.snapshot.id, source.id)) == pending
    with pytest.raises(NotFoundError):
        await transact(intake, lambda uow: uow.attachment_intake.get(draft.snapshot.id, uuid4()))
    assert pending.status is IntakeStatus.PENDING
    assert pending.source == source
    await transact(intake, lambda uow: uow.attachment_intake.reserve(draft, pending), commit=True)
    assert (await reload(sessions, draft)).snapshot.revision == draft.snapshot.revision
    await transact(
        intake,
        lambda uow: uow.attachment_intake.set_status(draft.snapshot.id, source.id, IntakeStatus.DISCARDED),
        commit=True,
    )
    assert await transact(intake, lambda uow: uow.attachment_intake.issues_for_draft(draft.snapshot.id)) == ()


@pytest.mark.parametrize("schematic", [False, True], ids=["media", "schematic"])
async def test_committed_processor_registration_recovers_intake_for_its_draft(
    migrated_session_factory: async_sessionmaker[AsyncSession], schematic: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    sessions = migrated_session_factory
    owner = await seed_account_and_version(sessions)
    draft = await create_draft(sessions, owner)
    other = await create_draft(sessions, owner)
    intake = partial(SqlAlchemyUnitOfWork, sessions, TEST_WORKER)
    source = SuppliedAttachment(
        uuid4(),
        "design.schem" if schematic else "image.jpg",
        "schematic" if schematic else "image",
        IntakeStatus.PENDING,
    )
    for target in (draft, other):
        async with intake() as uow:
            await uow.attachment_intake.reserve(target, source)
            await uow.commit()
    if schematic:
        current = await reload(sessions, draft)
        artifact = DraftSchematic(source.id, source.filename, "a" * 64, 3, DraftSchematicState.UPLOADING)
        async with intake() as uow:
            await uow.draft_schematics.register(current, artifact, owner)
            await uow.commit()
        assert await transact(intake, lambda uow: uow.attachment_intake.issues_for_draft(draft.snapshot.id))
        async with intake() as uow:
            await uow.draft_schematics.finish_upload(source.id, succeeded=True)
            await uow.commit()
    else:
        async with intake() as uow:
            await enqueue_upload(uow, upload(upload_id=source.id, draft_id=draft.snapshot.id), MediaLimits())
            await uow.commit()

    # Simulate the intake handler stopping after the processor committed and before recording READY.
    async with intake() as uow:
        assert (await uow.attachment_intake.list(draft.snapshot.id))[0].status is IntakeStatus.READY
        assert await uow.attachment_intake.issues_for_draft(draft.snapshot.id) == ()
        assert (await uow.attachment_intake.list(other.snapshot.id))[0].status is IntakeStatus.PENDING
        assert await uow.attachment_intake.issues_for_draft(other.snapshot.id)

    actor = UserActor(account_id=owner)
    drafts = SubmissionDraftService(CheckedInFormManifestRegistry(), uow_factory=intake, actor=actor)
    service = SubmissionAttachmentIntake(
        drafts, AsyncMock(spec=DraftSchematicService), None, uow_factory=intake, actor=actor
    )
    with monkeypatch.context() as patch:
        patch.setattr(
            PostgresAttachmentIntake, "set_status", AsyncMock(side_effect=RuntimeError("interrupted discard"))
        )
        with pytest.raises(RuntimeError, match="interrupted discard"):
            await service.discard(draft.snapshot.id, source.id)
    assert (await service.list(draft.snapshot.id))[0].status is IntakeStatus.READY
    await service.discard(draft.snapshot.id, source.id)
    assert (await service.list(draft.snapshot.id))[0].status is IntakeStatus.DISCARDED


@pytest.mark.parametrize("schematic", [False, True], ids=["media", "schematic"])
async def test_late_shared_registration_preserves_target_draft_discard(
    migrated_session_factory: async_sessionmaker[AsyncSession], schematic: bool
) -> None:
    sessions = migrated_session_factory
    owner = await seed_account_and_version(sessions)
    source = await create_draft(sessions, owner)
    target = await create_draft(sessions, owner)
    factory = partial(SqlAlchemyUnitOfWork, sessions, TEST_WORKER)
    file = SuppliedAttachment(
        uuid4(),
        "design.schem" if schematic else "image.jpg",
        "schematic" if schematic else "image",
        IntakeStatus.PENDING,
    )
    async with factory() as uow:
        await uow.attachment_intake.reserve(target, file)
        if schematic:
            artifact = DraftSchematic(file.id, file.filename, "a" * 64, 3, DraftSchematicState.UPLOADING)
            await uow.draft_schematics.register(source, artifact, owner)
            await uow.draft_schematics.finish_upload(file.id, succeeded=True)
        else:
            await enqueue_upload(uow, upload(upload_id=file.id, draft_id=source.snapshot.id), MediaLimits())
        await uow.commit()
    async with factory() as uow:
        await uow.attachment_intake.set_status(target.snapshot.id, file.id, IntakeStatus.DISCARDED)
        await uow.commit()

    discarded = await reload(sessions, target)
    async with factory() as uow:
        if schematic:
            await uow.draft_schematics.attach(await reload(sessions, source), discarded, file.id)
        else:
            assert await uow.media_jobs.attach(source.snapshot.id, target.snapshot.id, file.id, MediaLimits())
        await uow.commit()
    async with factory() as uow:
        assert (await uow.attachment_intake.list(target.snapshot.id))[0].status is IntakeStatus.DISCARDED
        if schematic:
            assert (await uow.draft_schematics.list(target.snapshot.id))[0].discarded
        else:
            assert (await uow.media_jobs.list_for_draft(target.snapshot.id))[0].status is MediaJobStatus.DISCARDED
    assert (await reload(sessions, target)).snapshot.revision == discarded.snapshot.revision


async def test_duplicate_shares_files_and_leaves_out_what_belongs_to_one_build(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    sessions = migrated_session_factory
    owner = await seed_account_and_version(sessions)
    draft = await create_draft(sessions, owner)
    factory = partial(SqlAlchemyUnitOfWork, sessions, TEST_WORKER)
    actor = UserActor(account_id=owner)
    drafts = SubmissionDraftService(CheckedInFormManifestRegistry(), uow_factory=factory, actor=actor)
    answers = {"display_name": "Bolt", "completion_date": "2024", "completion_evidence": "Video"}
    await drafts.apply_change(
        draft.snapshot.id,
        DraftChange(
            0,
            "web:browser",
            DraftChangeKey("fill-the-draft"),
            tuple(FieldOperation(uuid4(), key, FieldOperationKind.SET, value) for key, value in answers.items()),
        ),
        locale=None,
    )
    chosen, other, discarded, image = uuid4(), uuid4(), uuid4(), uuid4()
    for file_id in (chosen, other, discarded):
        current = await reload(sessions, draft)
        async with factory() as uow:
            artifact = DraftSchematic(file_id, f"{file_id}.schem", "a" * 64, 3, DraftSchematicState.UPLOADING)
            await uow.draft_schematics.register(current, artifact, owner)
            await uow.draft_schematics.finish_upload(file_id, succeeded=True)
            await uow.commit()
    for change in ("discard", "select_primary"):
        current = await reload(sessions, draft)
        async with factory() as uow:
            repository = uow.draft_schematics
            await getattr(repository, change)(current, discarded if change == "discard" else other)
            await uow.commit()
    async with factory() as uow:
        await enqueue_upload(uow, upload(upload_id=image, draft_id=draft.snapshot.id), MediaLimits())
        await uow.commit()
    service = SubmissionAttachmentIntake(
        drafts,
        AsyncMock(spec=DraftSchematicService),
        Mock(spec=MediaProcessingJobService, limits=MediaLimits()),
        uow_factory=factory,
        actor=actor,
    )
    manifest = build_submission_manifest()
    capabilities = frozenset(f.required_capability for f in manifest.fields_for("other") if f.required_capability)
    copy = await service.duplicate(draft.snapshot.id, client_capabilities=capabilities, locale=None)

    assert copy.snapshot.id != draft.snapshot.id
    assert copy.snapshot.answers == {"display_name": "Bolt"}
    async with factory() as uow:
        files = {item.id: item.primary for item in await uow.draft_schematics.list(copy.snapshot.id)}
        assert files == {chosen: False, other: True}
        assert [item.upload.id for item in await uow.media_jobs.list_for_draft(copy.snapshot.id)] == [image]
    # Removing a file from the copy leaves the original's.
    async with factory() as uow:
        assert await uow.media_jobs.discard(copy.snapshot.id, image)
        await uow.commit()
    async with factory() as uow:
        assert (await uow.media_jobs.list_for_draft(draft.snapshot.id))[0].status is not MediaJobStatus.DISCARDED
