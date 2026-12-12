"""PostgreSQL synchronized-draft repository integration tests."""

import asyncio
from dataclasses import replace
from functools import partial
from uuid import UUID

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from whenever import Instant

from squid.bootstrap.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.accounts.models import Account
from squid.core.builds.form import SubmissionOrigin
from squid.core.edits.domain import OperationReuseError
from squid.core.media.domain import MediaKind
from squid.core.media.domain.jobs import MediaJobStatus
from squid.core.media.models import MediaProcessingJobRecord, MediaUploadRecord
from squid.core.messages.domain import MessageSnapshot
from squid.core.pagination import FIRST_PAGE, Page, PageSelector
from squid.core.submissions.application import StoredDraft
from squid.core.submissions.domain import (
    DraftChange,
    DraftChangeKey,
    DraftRevisionConflictError,
    DraftSnapshot,
    DraftStatus,
    FieldOperation,
    FieldOperationKind,
    FinalizationJobStatus,
)
from squid.core.submissions.domain.source_files import SubmissionSourceFile
from squid.core.submissions.errors import DraftEditorLimitError, DraftStateConflictError
from squid.core.submissions.models.entities import (
    SubmissionDraft,
    SubmissionDraftChange,
)
from squid.core.submissions.models.finalization import SubmissionFinalizationJob
from tests.support.database import TEST_WORKER
from tests.support.unit_of_work import transact

DRAFT_ID = UUID("00000000-0000-4000-8000-000000000201")
NOW = Instant.parse_iso("2026-08-11T12:00:00Z")


@pytest.fixture
async def account_id(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> int:
    async with migrated_session_factory.begin() as session:
        account = Account()
        session.add(account)
        await session.flush()
        return account.id


def _stored(account_id: int, *, origin: SubmissionOrigin = SubmissionOrigin.WEB) -> StoredDraft:
    return StoredDraft(
        snapshot=DraftSnapshot(
            id=DRAFT_ID,
            owner_account_id=account_id,
            schema_id="build_submission.v1",
            schema_revision=2,
            category="other",
        ),
        origin=origin,
        created_at=NOW,
        updated_at=NOW,
        expires_at=NOW.add(days=7, days_assumed_24h_ok=True),
        source_installation_id=(
            UUID("00000000-0000-4000-8000-000000000299") if origin is SubmissionOrigin.PAPER else None
        ),
    )


def _change(*, key: str, operation_id: str) -> DraftChange:
    return DraftChange(
        base_revision=0,
        client_instance_id="web:integration-test",
        idempotency_key=DraftChangeKey(key),
        operations=(
            FieldOperation(
                UUID(operation_id),
                "display_name",
                FieldOperationKind.SET,
                key,
            ),
        ),
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("boolean_value", [False, True])
async def test_create_replays_change(
    boolean_value: bool,
    account_id: int,
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    repository = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)
    created = await transact(repository, lambda uow: uow.submission_drafts.create(_stored(account_id)), commit=True)
    change = _change(key="operation-a", operation_id="00000000-0000-4000-8000-000000000202")
    if boolean_value:
        change = replace(change, operations=(replace(change.operations[0], value=True),))

    applied = await transact(
        repository,
        lambda uow: uow.submission_drafts.apply_change(
            DRAFT_ID,
            account_id,
            change,
            updated_at=NOW.add(seconds=1),
            expires_at=NOW.add(days=7, seconds=1, days_assumed_24h_ok=True),
        ),
        commit=True,
    )
    replayed = await transact(
        repository,
        lambda uow: uow.submission_drafts.apply_change(
            DRAFT_ID,
            account_id,
            change,
            updated_at=NOW.add(seconds=2),
            expires_at=NOW.add(days=7, seconds=2, days_assumed_24h_ok=True),
        ),
        commit=True,
    )

    assert created.snapshot.revision == 0
    assert applied.draft.snapshot.revision == 1
    assert replayed.replayed is True
    assert replayed.draft.snapshot.revision == 1
    conflicts = (
        (replace(change, base_revision=99), account_id),
        (replace(change, client_instance_id="another-client"), account_id),
        (
            replace(change, operations=(replace(change.operations[0], value=1 if boolean_value else "different"),)),
            account_id,
        ),
        (change, account_id + 1),
    )
    for conflicting, actor_id in conflicts:
        with pytest.raises(OperationReuseError):
            async with repository() as uow:
                await uow.submission_drafts.replayed_change(
                    DRAFT_ID,
                    account_id,
                    conflicting,
                    actor_account_id=actor_id,
                )
        with pytest.raises(OperationReuseError):
            async with repository() as uow:
                await uow.submission_drafts.apply_change(
                    DRAFT_ID,
                    account_id,
                    conflicting,
                    actor_account_id=actor_id,
                    updated_at=NOW,
                    expires_at=NOW.add(hours=1),
                )
    async with migrated_session_factory() as session:
        changes = await session.scalar(select(func.count()).select_from(SubmissionDraftChange))
    assert changes == 1


@pytest.mark.asyncio
async def test_paper_draft_round_trip_retains_server_derived_installation(
    account_id: int,
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    repository = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)

    created = await transact(
        repository,
        lambda uow: uow.submission_drafts.create(_stored(account_id, origin=SubmissionOrigin.PAPER)),
        commit=True,
    )
    loaded = await transact(repository, lambda uow: uow.submission_drafts.get(created.snapshot.id))

    assert loaded is not None
    assert loaded.origin is SubmissionOrigin.PAPER
    assert loaded.source_installation_id == UUID("00000000-0000-4000-8000-000000000299")


@pytest.mark.asyncio
async def test_manifest_upgrade_is_optimistic_and_idempotent_by_target(
    account_id: int,
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    repository = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)
    await transact(repository, lambda uow: uow.submission_drafts.create(_stored(account_id)), commit=True)

    upgraded = await transact(
        repository,
        lambda uow: uow.submission_drafts.upgrade_manifest(
            DRAFT_ID,
            account_id,
            expected_revision=0,
            target_schema_revision=3,
            answers={"completion": "Built at spawn"},
            updated_at=NOW.add(seconds=1),
            expires_at=NOW.add(days=7, seconds=1, days_assumed_24h_ok=True),
        ),
        commit=True,
    )
    replayed = await transact(
        repository,
        lambda uow: uow.submission_drafts.upgrade_manifest(
            DRAFT_ID,
            account_id,
            expected_revision=0,
            target_schema_revision=3,
            answers={"completion": "ignored replay payload"},
            updated_at=NOW.add(seconds=2),
            expires_at=NOW.add(days=7, seconds=2, days_assumed_24h_ok=True),
        ),
        commit=True,
    )

    assert upgraded.draft.snapshot.schema_revision == 3
    assert upgraded.draft.snapshot.revision == 1
    assert upgraded.draft.snapshot.answers == {"completion": "Built at spawn"}
    assert replayed.replayed
    assert replayed.draft == upgraded.draft


@pytest.mark.asyncio
async def test_active_draft_discovery_is_newest_first_and_excludes_inactive_rows(
    account_id: int,
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    repository = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)
    first = replace(
        _stored(account_id),
        snapshot=replace(_stored(account_id).snapshot, id=UUID("00000000-0000-4000-8000-000000000210")),
    )
    newest = replace(
        first,
        snapshot=replace(first.snapshot, id=UUID("00000000-0000-4000-8000-000000000211")),
        updated_at=NOW.add(seconds=2),
    )
    expired = replace(
        first,
        snapshot=replace(first.snapshot, id=UUID("00000000-0000-4000-8000-000000000212")),
        expires_at=NOW.add(seconds=1),
    )
    submitted = replace(
        first,
        snapshot=replace(
            first.snapshot,
            id=UUID("00000000-0000-4000-8000-000000000213"),
            status=DraftStatus.SUBMITTED,
        ),
    )
    for draft in (first, newest, expired, submitted):
        await transact(repository, lambda uow, draft=draft: uow.submission_drafts.create(draft), commit=True)

    discovery_time = NOW.add(seconds=2)
    discovered = await transact(
        repository,
        lambda uow: uow.submission_drafts.list_active_for_account(
            account_id, now=discovery_time, selector=FIRST_PAGE, page_size=10
        ),
    )

    assert tuple(draft.snapshot.id for draft in discovered.items) == (newest.snapshot.id, first.snapshot.id)
    limited = await transact(
        repository,
        lambda uow: uow.submission_drafts.list_active_for_account(
            account_id, now=discovery_time, selector=FIRST_PAGE, page_size=1
        ),
    )
    assert limited.items == (newest,)


async def test_active_discovery_pages_owned_shared_and_inferred_drafts(
    account_id: int,
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with migrated_session_factory.begin() as session:
        other = Account()
        session.add(other)
        await session.flush()
        other_id = other.id

    repository = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)
    owned = _stored(account_id)
    async with repository() as uow:
        drafts = uow.submission_drafts
        # The ten newer drafts fill the owner's creation quota. Equal timestamps exercise the ID tie-breaker.
        recent = []
        for i in range(10):
            snapshot = replace(owned.snapshot, id=UUID(int=1000 + i))
            recent.append(snapshot.id)
            await drafts.create(replace(owned, snapshot=snapshot, updated_at=NOW.add(seconds=1)))
        shared = replace(
            _stored(other_id),
            snapshot=replace(
                owned.snapshot, id=UUID(int=1100), owner_account_id=other_id, status=DraftStatus.PROCESSING
            ),
        )
        await drafts.create(shared)
        await drafts.add_editor(shared.snapshot.id, account_id, limit=1)
        inferred = replace(
            owned,
            origin=SubmissionOrigin.DISCORD,
            inferred=True,
            snapshot=replace(owned.snapshot, id=UUID(int=1200), status=DraftStatus.NEEDS_ATTENTION),
        )
        await drafts.create(inferred)
        await drafts.create(replace(shared, snapshot=replace(shared.snapshot, id=UUID(int=1300))))
        await uow.commit()

    async def read(selector: PageSelector, size: int) -> Page[StoredDraft]:
        return await transact(
            repository,
            lambda uow: uow.submission_drafts.list_active_for_account(
                account_id, selector=selector, page_size=size, now=NOW.add(seconds=2)
            ),
        )

    first = await read(FIRST_PAGE, 6)
    assert first.total == 12
    assert first.prev is None
    assert first.next is not None
    second = await read(first.next.selector(), 6)
    assert second.next is None
    assert second.prev is not None
    assert [draft.snapshot.id for draft in (*first.items, *second.items)] == [
        *reversed(recent),
        inferred.snapshot.id,
        shared.snapshot.id,
    ]
    assert second.items[-1].editor_account_ids == {account_id}
    assert (await read(second.prev.selector(), 6)).items == first.items
    assert len((await read(FIRST_PAGE, 20)).items) == 12


@pytest.mark.asyncio
async def test_concurrent_same_revision_changes_have_one_winner(
    account_id: int,
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    repository = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)
    await transact(repository, lambda uow: uow.submission_drafts.create(_stored(account_id)), commit=True)
    changes = (
        _change(key="operation-a", operation_id="00000000-0000-4000-8000-000000000203"),
        _change(key="operation-b", operation_id="00000000-0000-4000-8000-000000000204"),
    )

    # The revision conflict is expected; wait for the winning transaction to settle as well.
    results = await asyncio.gather(
        *(
            transact(
                repository,
                lambda uow, change=change, index=index: uow.submission_drafts.apply_change(
                    DRAFT_ID,
                    account_id,
                    change,
                    updated_at=NOW.add(seconds=index),
                    expires_at=NOW.add(days=7, seconds=index, days_assumed_24h_ok=True),
                ),
                commit=True,
            )
            for index, change in enumerate(changes, start=1)
        ),
        return_exceptions=True,
    )

    assert sum(not isinstance(result, BaseException) for result in results) == 1
    assert sum(isinstance(result, DraftRevisionConflictError) for result in results) == 1


@pytest.mark.asyncio
async def test_expired_drafts_stop_consuming_capacity_and_can_be_marked_expired(
    account_id: int,
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    repository = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)
    stored = _stored(account_id)
    stored = StoredDraft(
        snapshot=stored.snapshot,
        origin=stored.origin,
        created_at=stored.created_at,
        updated_at=stored.updated_at,
        expires_at=NOW.add(seconds=1),
    )
    await transact(repository, lambda uow: uow.submission_drafts.create(stored), commit=True)

    assert await transact(repository, lambda uow: uow.submission_drafts.expire_due(now=NOW), commit=True) == 0
    assert (
        await transact(repository, lambda uow: uow.submission_drafts.expire_due(now=NOW.add(seconds=2)), commit=True)
        == 1
    )
    assert await transact(
        repository,
        lambda uow: uow.submission_drafts.list_active_for_account(
            account_id, now=NOW.add(seconds=2), selector=FIRST_PAGE, page_size=10
        ),
    ) == Page((), 0, None, None)


@pytest.mark.asyncio
async def test_expiry_fences_finalization_and_discards_media(
    account_id: int,
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    repository = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)
    stored = _stored(account_id)
    stored = replace(
        stored,
        snapshot=replace(stored.snapshot, status=DraftStatus.NEEDS_ATTENTION),
        expires_at=NOW.add(seconds=1),
    )
    await transact(repository, lambda uow: uow.submission_drafts.create(stored), commit=True)
    upload_id = UUID("00000000-0000-4000-8000-000000000205")
    async with migrated_session_factory.begin() as session:
        for attempt_number in (1, 2):
            session.add(
                SubmissionFinalizationJob(
                    draft_id=DRAFT_ID,
                    attempt_number=attempt_number,
                    draft_revision=0,
                    payload=None,
                    payload_sha256=None,
                    status=FinalizationJobStatus.NEEDS_ATTENTION,
                    available_at=NOW,
                    attention_at=NOW,
                    attention_issues=[{"field_id": "schematic", "reason": "schematic_required"}],
                    created_at=NOW,
                    updated_at=NOW,
                )
            )
        session.add(
            MediaUploadRecord(
                id=upload_id,
                draft_id=DRAFT_ID,
                kind=MediaKind.IMAGE,
                source_content_type="image/png",
                source_byte_size=3,
                source_sha256="a" * 64,
                source_object_key=f"media/raw/{upload_id}",
                created_at=NOW,
            )
        )
        await session.flush()
        session.add(MediaProcessingJobRecord(upload_id=upload_id, status=MediaJobStatus.PENDING, available_at=NOW))

    assert (
        await transact(repository, lambda uow: uow.submission_drafts.expire_due(now=NOW.add(seconds=2)), commit=True)
        == 1
    )
    async with migrated_session_factory() as session:
        draft = await session.get(SubmissionDraft, DRAFT_ID)
        finalization = await session.scalar(
            select(SubmissionFinalizationJob).where(SubmissionFinalizationJob.draft_id == DRAFT_ID)
        )
        media = await session.get(MediaProcessingJobRecord, upload_id)

    assert draft is not None
    assert draft.status is DraftStatus.EXPIRED
    assert finalization is None
    assert media is not None
    assert media.status == "discarded"
    assert media.discarded_at == NOW.add(seconds=2)


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [DraftStatus.PROCESSING, DraftStatus.SUBMITTED, DraftStatus.EXPIRED])
async def test_delete_owned_rechecks_noneditable_status_under_repository_lock(
    account_id: int,
    migrated_session_factory: async_sessionmaker[AsyncSession],
    status: DraftStatus,
) -> None:
    repository = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)
    await transact(repository, lambda uow: uow.submission_drafts.create(_stored(account_id)), commit=True)
    async with migrated_session_factory.begin() as session:
        draft = await session.get(SubmissionDraft, DRAFT_ID)
        assert draft is not None
        draft.status = status

    with pytest.raises(DraftStateConflictError) as exc_info:
        await transact(repository, lambda uow: uow.submission_drafts.delete_owned(DRAFT_ID, account_id), commit=True)

    assert exc_info.value.public_context == {"status": status.value, "operation": "delete"}
    assert await transact(repository, lambda uow: uow.submission_drafts.get(DRAFT_ID)) is not None


@pytest.mark.asyncio
async def test_delete_owned_accepts_needs_attention(
    account_id: int,
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    repository = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)
    await transact(repository, lambda uow: uow.submission_drafts.create(_stored(account_id)), commit=True)
    async with migrated_session_factory.begin() as session:
        draft = await session.get(SubmissionDraft, DRAFT_ID)
        assert draft is not None
        draft.status = DraftStatus.NEEDS_ATTENTION

    assert (
        await transact(repository, lambda uow: uow.submission_drafts.delete_owned(DRAFT_ID, account_id), commit=True)
        is True
    )
    assert await transact(repository, lambda uow: uow.submission_drafts.get(DRAFT_ID)) is None


@pytest.mark.parametrize("inferred", [False, True])
async def test_concurrent_creation_respects_capacity_and_replays_stable_sources(
    account_id: int,
    migrated_session_factory: async_sessionmaker[AsyncSession],
    inferred: bool,
) -> None:
    from anyio import create_task_group

    from squid.core.submissions.errors import DraftCapacityExceededError

    repository = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)
    now = Instant.now()
    template = replace(
        _stored(account_id, origin=SubmissionOrigin.DISCORD),
        inferred=inferred,
        created_at=now,
        updated_at=now,
        expires_at=now.add(days=7, days_assumed_24h_ok=True),
    )
    accepted: list[StoredDraft] = []
    rejected: list[DraftCapacityExceededError] = []

    async def create(identifier: int) -> None:
        draft = replace(template, snapshot=replace(template.snapshot, id=UUID(int=identifier)))
        try:
            accepted.append(
                await transact(repository, lambda uow: uow.submission_drafts.create(draft, capacity=1), commit=True)
            )
        except DraftCapacityExceededError as error:
            rejected.append(error)

    async with create_task_group() as tasks:
        tasks.start_soon(create, 800)
        tasks.start_soon(create, 801)
    assert len(accepted) == 1
    assert len(rejected) == 1
    replayed = await transact(
        repository, lambda uow: uow.submission_drafts.create(accepted[0], capacity=1), commit=True
    )
    assert replayed.snapshot.id == accepted[0].snapshot.id

    # Inferred and manually created drafts consume separate admission limits.
    other_pool = replace(template, inferred=not inferred, snapshot=replace(template.snapshot, id=UUID(int=802)))
    assert (
        await transact(repository, lambda uow: uow.submission_drafts.create(other_pool, capacity=1), commit=True)
    ).inferred is not inferred


async def test_stable_draft_identity_rejects_changed_inference_origin(
    account_id: int,
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    repository = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)
    source = SubmissionSourceFile(
        UUID(int=804),
        "source.png",
        "image/png",
        "https://cdn.discordapp.com/attachments/source.png",
        4,
    )
    retained = replace(
        _stored(account_id, origin=SubmissionOrigin.DISCORD),
        inferred=True,
        source_messages=(MessageSnapshot(40, content="original"),),
        source_files=(source,),
        inference_run_id=UUID(int=805),
    )
    await transact(repository, lambda uow: uow.submission_drafts.create(retained), commit=True)

    with pytest.raises(DraftStateConflictError):
        await transact(
            repository,
            lambda uow: uow.submission_drafts.create(
                replace(retained, source_messages=(MessageSnapshot(40, content="changed"),))
            ),
            commit=True,
        )
    with pytest.raises(DraftStateConflictError):
        await transact(
            repository,
            lambda uow: uow.submission_drafts.create(replace(retained, inference_run_id=UUID(int=806))),
            commit=True,
        )


async def test_ingested_drafts_without_expiry_stay_in_the_correction_inbox(
    account_id: int,
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    repository = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)
    stored = _stored(account_id, origin=SubmissionOrigin.DISCORD)
    ingested = replace(
        stored,
        snapshot=replace(stored.snapshot, status=DraftStatus.NEEDS_ATTENTION),
        expires_at=None,
        inferred=True,
        inference_run_id=UUID(int=807),
    )
    await transact(repository, lambda uow: uow.submission_drafts.create(ingested), commit=True)
    later = NOW.add(days=400, days_assumed_24h_ok=True)

    assert await transact(repository, lambda uow: uow.submission_drafts.expire_due(now=later), commit=True) == 0
    inbox = await transact(
        repository, lambda uow: uow.submission_drafts.list_attention(selector=FIRST_PAGE, page_size=10, now=later)
    )
    assert [draft.snapshot.id for draft in inbox.items] == [DRAFT_ID]
    assert inbox.items[0].expires_at is None


async def test_inferred_capacity_is_global_and_expiry_releases_it(
    account_id: int,
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    from squid.core.submissions.errors import DraftCapacityExceededError

    repository = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)
    async with migrated_session_factory.begin() as session:
        other = Account()
        session.add(other)
        await session.flush()
        other_id = other.id
    now = Instant.now()
    expires_at = now.add(days=7, days_assumed_24h_ok=True)
    first = replace(
        _stored(account_id, origin=SubmissionOrigin.DISCORD),
        inferred=True,
        created_at=now,
        updated_at=now,
        expires_at=expires_at,
    )
    await transact(repository, lambda uow: uow.submission_drafts.create(first, capacity=1), commit=True)
    second = replace(first, snapshot=replace(first.snapshot, id=UUID(int=803), owner_account_id=other_id))
    with pytest.raises(DraftCapacityExceededError):
        await transact(repository, lambda uow: uow.submission_drafts.create(second, capacity=1), commit=True)
    await transact(repository, lambda uow: uow.submission_drafts.expire_due(now=expires_at), commit=True)
    assert (
        await transact(repository, lambda uow: uow.submission_drafts.create(second, capacity=1), commit=True)
    ).snapshot.owner_account_id == other_id


async def test_staff_edit_retains_owner_and_records_actual_actor(
    account_id: int,
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with migrated_session_factory.begin() as session:
        staff = Account()
        session.add(staff)
        await session.flush()
        staff_id = staff.id
    drafts = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)
    stored = replace(
        _stored(account_id), snapshot=replace(_stored(account_id).snapshot, status=DraftStatus.NEEDS_ATTENTION)
    )
    await transact(drafts, lambda uow: uow.submission_drafts.create(stored), commit=True)
    assert [
        draft.snapshot.id
        for draft in (
            await transact(
                drafts, lambda uow: uow.submission_drafts.list_attention(selector=FIRST_PAGE, page_size=1, now=NOW)
            )
        ).items
    ] == [DRAFT_ID]
    later = await transact(
        drafts, lambda uow: uow.submission_drafts.list_attention(selector=PageSelector(offset=1), page_size=1, now=NOW)
    )
    assert later.items == ()
    assert later.total == 1
    changed = await transact(
        drafts,
        lambda uow: uow.submission_drafts.apply_change(
            DRAFT_ID,
            account_id,
            _change(key="staff-correction", operation_id="00000000-0000-4000-8000-000000000299"),
            updated_at=NOW,
            expires_at=stored.expires_at,
            actor_account_id=staff_id,
        ),
        commit=True,
    )
    assert changed.draft.snapshot.owner_account_id == account_id
    async with migrated_session_factory() as session:
        assert await session.scalar(select(SubmissionDraftChange.actor_account_id)) == staff_id
    corrected = await transact(
        drafts, lambda uow: uow.submission_drafts.list_attention(selector=FIRST_PAGE, page_size=1, now=NOW)
    )
    assert corrected.items == ()


async def test_editors_load_with_the_draft_and_see_it_listed(
    account_id: int,
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    repository = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)
    async with migrated_session_factory.begin() as session:
        editor = Account()
        session.add(editor)
        await session.flush()
        editor_id = editor.id
    await transact(repository, lambda uow: uow.submission_drafts.create(_stored(account_id)), commit=True)

    added = await transact(
        repository, lambda uow: uow.submission_drafts.add_editor(DRAFT_ID, editor_id, limit=1), commit=True
    )
    again = await transact(
        repository, lambda uow: uow.submission_drafts.add_editor(DRAFT_ID, editor_id, limit=1), commit=True
    )
    with pytest.raises(DraftEditorLimitError):
        await transact(repository, lambda uow: uow.submission_drafts.add_editor(DRAFT_ID, account_id, limit=1))
    loaded = await transact(repository, lambda uow: uow.submission_drafts.get(DRAFT_ID))
    shared = await transact(
        repository,
        lambda uow: uow.submission_drafts.list_active_for_account(
            editor_id, now=NOW, selector=FIRST_PAGE, page_size=10
        ),
    )

    assert added.editor_account_ids == again.editor_account_ids == {editor_id}
    assert loaded is not None
    assert loaded.editor_account_ids == {editor_id}
    assert [draft.snapshot.id for draft in shared.items] == [DRAFT_ID]
    assert shared.items[0].editor_account_ids == {editor_id}

    removed = await transact(
        repository, lambda uow: uow.submission_drafts.remove_editor(DRAFT_ID, editor_id), commit=True
    )
    assert removed.editor_account_ids == frozenset()
    assert await transact(
        repository,
        lambda uow: uow.submission_drafts.list_active_for_account(
            editor_id, now=NOW, selector=FIRST_PAGE, page_size=10
        ),
    ) == Page((), 0, None, None)
