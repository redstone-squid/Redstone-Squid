"""Persisted media jobs, claim ownership, and artifact cleanup against PostgreSQL."""

import asyncio
import hashlib
from collections.abc import Awaitable, Callable
from datetime import timedelta
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import override
from uuid import UUID, uuid4

import pytest
from sqlalchemy import delete as sql_delete
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from whenever import Instant

from squid.bootstrap.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.accounts.models import Account
from squid.core.actors import WorkerActor
from squid.core.artifacts import ArtifactMetadata
from squid.core.artifacts.infrastructure import LocalArtifactStore
from squid.core.builds.form import SubmissionOrigin
from squid.core.media.application.jobs import (
    MediaArtifactCleanupInProgressError,
    MediaArtifactCleanupOutcome,
    MediaDraftUploadAuthorization,
    MediaEnqueueOutcome,
    MediaProcessingJobService,
    MediaUploadConflictError,
    MediaUploadMetadata,
    MediaUploadSubmission,
    StoredMediaArtifact,
    TerminalMediaSource,
)
from squid.core.media.domain import MediaKind, MediaLimits
from squid.core.media.domain.jobs import MediaArtifactRole, MediaJobStatus
from squid.core.media.errors import (
    MediaDraftNotFoundError,
    MediaDraftRevisionConflictError,
    MediaDraftStateConflictError,
    MediaJobArtifactError,
    MediaLimitExceededError,
)
from squid.core.media.models import (
    MediaArtifactObjectRecord,
    MediaArtifactPublicationRecord,
    MediaArtifactRecord,
    MediaProcessingJobRecord,
)
from squid.core.submissions.domain import DraftStatus
from squid.core.submissions.models.entities import SubmissionDraft
from squid.core.unit_of_work import UnitOfWorkFactory
from tests.support.database import TEST_WORKER
from tests.support.unit_of_work import transact

pytestmark = pytest.mark.asyncio

DRAFT_ID = UUID("84ab2da9-c27e-4d37-98c6-973bcc92f5e4")
OTHER_DRAFT_ID = UUID("95bc3eba-d38f-4e48-a9d7-a84cda03f6e5")
UPLOAD_ID = UUID("75043a53-05ae-4097-bbf4-4eae1d6b088c")
LIMITS = MediaLimits()


@pytest.fixture
async def async_session_factory(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> async_sessionmaker[AsyncSession]:
    await create_submission_draft(migrated_session_factory)
    return migrated_session_factory


async def create_submission_draft(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    draft_id: UUID = DRAFT_ID,
    status: DraftStatus = DraftStatus.EDITING,
) -> None:
    now = Instant.now()
    async with session_factory.begin() as session:
        account = Account()
        session.add(account)
        await session.flush()
        session.add(
            SubmissionDraft(
                id=draft_id,
                owner_account_id=account.id,
                schema_id="build_submission.v1",
                schema_revision=1,
                category="other",
                status=status,
                answers={},
                origin=SubmissionOrigin.WEB,
                created_at=now,
                updated_at=now,
                expires_at=now.add(days=7, days_assumed_24h_ok=True),
            )
        )


def upload(
    *,
    source: bytes = b"raw-image",
    upload_id: UUID = UPLOAD_ID,
    draft_id: UUID = DRAFT_ID,
) -> MediaUploadMetadata:
    digest = hashlib.sha256(source).hexdigest()
    return MediaUploadMetadata(
        id=upload_id,
        draft_id=draft_id,
        kind=MediaKind.IMAGE,
        source_content_type="image/jpeg",
        source_byte_size=len(source),
        source_sha256=digest,
        source_object_key=f"media/raw/{upload_id}/{digest}",
    )


async def enqueue_upload(
    uow: SqlAlchemyUnitOfWork, metadata: MediaUploadMetadata, limits: MediaLimits
) -> MediaEnqueueOutcome:
    draft = await uow.submission_drafts.get(metadata.draft_id)
    assert draft is not None
    return await uow.media_jobs.enqueue(
        metadata,
        limits,
        authorization=MediaDraftUploadAuthorization(draft.snapshot.owner_account_id, draft.snapshot.revision),
    )


def completed_artifacts() -> tuple[StoredMediaArtifact, ...]:
    """Return shared artifact metadata without creating files in object storage."""
    output = b"normalized"
    report = b'{"schema_version":1}'
    return (
        StoredMediaArtifact(
            role=MediaArtifactRole.OUTPUT,
            object_key=f"media/normalized/aa/{hashlib.sha256(output).hexdigest()}",
            content_type="image/png",
            byte_size=len(output),
            sha256=hashlib.sha256(output).hexdigest(),
            width=2,
            height=2,
        ),
        StoredMediaArtifact(
            role=MediaArtifactRole.REPORT,
            object_key=f"media/reports/bb/{hashlib.sha256(report).hexdigest()}",
            content_type="application/json",
            byte_size=len(report),
            sha256=hashlib.sha256(report).hexdigest(),
            width=None,
            height=None,
        ),
    )


async def test_identical_enqueue_is_retry_safe_but_mismatched_metadata_conflicts(
    async_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    repository = partial(SqlAlchemyUnitOfWork, async_session_factory, TEST_WORKER)
    metadata = upload()

    assert (await transact(repository, lambda uow: enqueue_upload(uow, metadata, LIMITS), commit=True)).created is True
    assert (await transact(repository, lambda uow: enqueue_upload(uow, metadata, LIMITS), commit=True)).created is False
    with pytest.raises(MediaUploadConflictError):
        await transact(repository, lambda uow: enqueue_upload(uow, upload(source=b"different"), LIMITS), commit=True)

    snapshot = await transact(repository, lambda uow: uow.media_jobs.get(UPLOAD_ID))
    assert snapshot is not None
    assert snapshot.status is MediaJobStatus.PENDING
    assert snapshot.upload.source_sha256 == metadata.source_sha256


async def test_stale_replay_preserves_the_registered_raw_source(
    async_session_factory: async_sessionmaker[AsyncSession], tmp_path: Path
) -> None:
    store = LocalArtifactStore(tmp_path)
    factory = partial(SqlAlchemyUnitOfWork, async_session_factory, TEST_WORKER)
    jobs = MediaProcessingJobService(store, uow_factory=factory, actor=WorkerActor(worker_name="test"))
    async with async_session_factory() as session:
        draft = await session.get_one(SubmissionDraft, DRAFT_ID)
        authority = MediaDraftUploadAuthorization(draft.owner_account_id, draft.revision)
    submission = MediaUploadSubmission(DRAFT_ID, MediaKind.IMAGE, b"photo", "image/jpeg", UPLOAD_ID)
    await jobs.submit(submission, authorization=authority)
    async with async_session_factory.begin() as session:
        await session.execute(update(SubmissionDraft).values(revision=SubmissionDraft.revision + 1))
    with pytest.raises(MediaDraftRevisionConflictError):
        await jobs.submit(submission, authorization=authority)
    job = await jobs.get(UPLOAD_ID)
    assert job is not None
    assert await store.get(job.upload.source_object_key, max_bytes=8) == b"photo"


async def test_abandoned_raw_source_is_recovered_by_object_cleanup(
    async_session_factory: async_sessionmaker[AsyncSession], tmp_path: Path
) -> None:
    factory = partial(SqlAlchemyUnitOfWork, async_session_factory, TEST_WORKER)
    store = LocalArtifactStore(tmp_path)
    jobs = MediaProcessingJobService(store, uow_factory=factory, actor=WorkerActor(worker_name="test"))
    metadata = upload()
    await transact(factory, lambda uow: uow.media_jobs.stage_source(metadata), commit=True)
    await store.put(metadata.source_object_key, b"raw-image", content_type=metadata.source_content_type)
    assert (await jobs.cleanup_artifacts()).attempted == 0
    async with async_session_factory.begin() as session:
        await session.execute(update(MediaArtifactObjectRecord).values(available_at=func.now()))
    assert (await jobs.cleanup_artifacts()).deleted == 1
    assert await store.stat(metadata.source_object_key) is None


async def test_expired_raw_write_cannot_publish_after_cleanup(
    async_session_factory: async_sessionmaker[AsyncSession], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = LocalArtifactStore(tmp_path)
    factory = partial(SqlAlchemyUnitOfWork, async_session_factory, TEST_WORKER)
    jobs = MediaProcessingJobService(store, uow_factory=factory, actor=WorkerActor(worker_name="test"))
    async with async_session_factory() as session:
        draft = await session.get_one(SubmissionDraft, DRAFT_ID)
        authority = MediaDraftUploadAuthorization(draft.owner_account_id, draft.revision)
    write = store.put
    written = []

    async def finish_late(key: str, data: bytes, *, content_type: str) -> ArtifactMetadata:
        async with async_session_factory.begin() as session:
            await session.execute(update(MediaArtifactObjectRecord).values(available_at=func.now()))
        assert (await jobs.cleanup_artifacts()).deleted == 1
        written.append(key)
        return await write(key, data, content_type=content_type)

    monkeypatch.setattr(store, "put", finish_late)
    with pytest.raises(MediaJobArtifactError, match="expired"):
        await jobs.submit(
            MediaUploadSubmission(DRAFT_ID, MediaKind.IMAGE, b"photo", "image/jpeg", UPLOAD_ID), authorization=authority
        )
    assert await jobs.get(UPLOAD_ID) is None
    assert len(written) == 1
    assert await store.stat(written[0]) is None


async def test_reclaim_uses_a_new_token_and_stale_worker_cannot_complete(
    async_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    repository = partial(SqlAlchemyUnitOfWork, async_session_factory, TEST_WORKER)
    await transact(repository, lambda uow: enqueue_upload(uow, upload(), LIMITS), commit=True)
    (first,) = await transact(repository, lambda uow: uow.media_jobs.claim(limit=1), commit=True)
    assert await transact(repository, lambda uow: uow.media_jobs.claim(limit=1), commit=True) == ()

    async with async_session_factory.begin() as session:
        await session.execute(
            update(MediaProcessingJobRecord)
            .where(MediaProcessingJobRecord.upload_id == UPLOAD_ID)
            .values(claimed_at=first.claimed_at.subtract(minutes=6))
        )
    (second,) = await transact(repository, lambda uow: uow.media_jobs.claim(limit=1), commit=True)

    assert second.claim_token != first.claim_token
    assert (
        await transact(
            repository, lambda uow: uow.media_jobs.complete(first, completed_artifacts(), LIMITS), commit=True
        )
        is False
    )
    assert (
        await transact(
            repository, lambda uow: uow.media_jobs.complete(second, completed_artifacts(), LIMITS), commit=True
        )
        is True
    )
    snapshot = await transact(repository, lambda uow: uow.media_jobs.get(UPLOAD_ID))
    assert snapshot is not None
    assert snapshot.status is MediaJobStatus.COMPLETED
    assert snapshot.claim_token is None
    assert {artifact.role for artifact in snapshot.artifacts} == {
        MediaArtifactRole.OUTPUT,
        MediaArtifactRole.REPORT,
    }

    assert tuple(await transact(repository, lambda uow: uow.media_jobs.terminal_sources(limit=10))) == (
        TerminalMediaSource(UPLOAD_ID, upload().source_object_key),
    )


async def test_heartbeat_keeps_long_media_work_owned_and_fences_an_old_token(
    async_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    repository = partial(SqlAlchemyUnitOfWork, async_session_factory, TEST_WORKER)
    await transact(repository, lambda uow: enqueue_upload(uow, upload(), LIMITS), commit=True)
    (first,) = await transact(repository, lambda uow: uow.media_jobs.claim(limit=1), commit=True)
    artifacts = completed_artifacts()
    assert await transact(repository, lambda uow: uow.media_jobs.track_artifacts(first, artifacts), commit=True)
    async with async_session_factory.begin() as session:
        await session.execute(
            update(MediaProcessingJobRecord)
            .where(MediaProcessingJobRecord.upload_id == UPLOAD_ID)
            .values(claimed_at=first.claimed_at.subtract(minutes=6))
        )

    assert await transact(repository, lambda uow: uow.media_jobs.heartbeat(first), commit=True)
    assert await transact(repository, lambda uow: uow.media_jobs.claim(limit=1), commit=True) == ()
    async with async_session_factory() as session:
        expiries = tuple((await session.scalars(select(MediaArtifactPublicationRecord.expires_at))).all())
    assert len(expiries) == 2
    assert all(expiry > Instant.now().add(hours=47) for expiry in expiries)

    async with async_session_factory.begin() as session:
        await session.execute(
            update(MediaProcessingJobRecord)
            .where(MediaProcessingJobRecord.upload_id == UPLOAD_ID)
            .values(claimed_at=first.claimed_at.subtract(minutes=6))
        )
    (second,) = await transact(repository, lambda uow: uow.media_jobs.claim(limit=1), commit=True)
    assert await transact(repository, lambda uow: uow.media_jobs.heartbeat(first), commit=True) is False
    assert (
        await transact(repository, lambda uow: uow.media_jobs.complete(first, artifacts, LIMITS), commit=True) is False
    )
    assert await transact(repository, lambda uow: uow.media_jobs.heartbeat(second), commit=True)


async def test_cleanup_preserves_shared_objects_until_every_reference_is_discarded(
    async_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    repository = partial(SqlAlchemyUnitOfWork, async_session_factory, TEST_WORKER)
    first = upload()
    second = upload(upload_id=uuid4(), source=b"another raw image")
    await transact(repository, lambda uow: enqueue_upload(uow, first, LIMITS), commit=True)
    (first_claim,) = await transact(repository, lambda uow: uow.media_jobs.claim(limit=1), commit=True)
    artifacts = completed_artifacts()
    assert await transact(repository, lambda uow: uow.media_jobs.complete(first_claim, artifacts, LIMITS), commit=True)
    await transact(repository, lambda uow: enqueue_upload(uow, second, LIMITS), commit=True)
    (second_claim,) = await transact(repository, lambda uow: uow.media_jobs.claim(limit=1), commit=True)
    assert await transact(repository, lambda uow: uow.media_jobs.complete(second_claim, artifacts, LIMITS), commit=True)
    deleted: list[str] = []

    async def delete(object_key: str) -> None:
        deleted.append(object_key)

    assert await transact(repository, lambda uow: uow.media_jobs.discard(DRAFT_ID, first.id), commit=True)
    still_referenced = await cleanup_artifacts(repository, delete, limit=10)
    assert (still_referenced.attempted, still_referenced.deleted, still_referenced.failed) == (0, 0, 0)
    assert deleted == []

    assert await transact(repository, lambda uow: uow.media_jobs.discard(DRAFT_ID, second.id), commit=True)
    unreferenced = await cleanup_artifacts(repository, delete, limit=10)
    assert (unreferenced.attempted, unreferenced.deleted, unreferenced.failed) == (2, 2, 0)
    assert set(deleted) == {artifact.object_key for artifact in artifacts}
    snapshots = await transact(repository, lambda uow: uow.media_jobs.list_for_draft(DRAFT_ID))
    assert all(snapshot.status is MediaJobStatus.DISCARDED for snapshot in snapshots)
    assert all(snapshot.artifacts == artifacts for snapshot in snapshots)


async def test_artifact_cleanup_failure_is_durably_retried(
    async_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    repository = partial(SqlAlchemyUnitOfWork, async_session_factory, TEST_WORKER)
    await transact(repository, lambda uow: enqueue_upload(uow, upload(), LIMITS), commit=True)
    (claim,) = await transact(repository, lambda uow: uow.media_jobs.claim(limit=1), commit=True)
    artifacts = completed_artifacts()
    assert await transact(repository, lambda uow: uow.media_jobs.track_artifacts(claim, artifacts), commit=True)
    assert await transact(repository, lambda uow: uow.media_jobs.track_artifacts(claim, artifacts), commit=True)
    async with async_session_factory() as session:
        assert await session.scalar(select(func.count()).select_from(MediaArtifactPublicationRecord)) == 2
    assert (
        await transact(
            repository, lambda uow: uow.media_jobs.fail(claim, "invalid", max_attempts=1, terminal=True), commit=True
        )
    ).dead
    await transact(repository, lambda uow: uow.media_jobs.release_artifacts(claim, artifacts), commit=True)

    async def unavailable(_object_key: str) -> None:
        raise OSError("storage unavailable")

    failed = await cleanup_artifacts(repository, unavailable, limit=10)
    assert (failed.attempted, failed.deleted, failed.failed) == (2, 0, 2)
    async with async_session_factory() as session:
        rows = tuple((await session.scalars(select(MediaArtifactObjectRecord))).all())
    assert {row.attempts for row in rows} == {1}
    assert {row.last_error for row in rows} == {"OSError"}
    assert all(row.deleted_at is None for row in rows)

    async with async_session_factory.begin() as session:
        await session.execute(update(MediaArtifactObjectRecord).values(available_at=func.now()))
    deleted: list[str] = []

    async def delete(object_key: str) -> None:
        deleted.append(object_key)

    retried = await cleanup_artifacts(repository, delete, limit=10)
    assert (retried.attempted, retried.deleted, retried.failed) == (2, 2, 0)
    assert set(deleted) == {artifact.object_key for artifact in artifacts}


async def test_publication_lease_survives_discard_until_the_writer_releases_it(
    async_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    repository = partial(SqlAlchemyUnitOfWork, async_session_factory, TEST_WORKER)
    metadata = upload()
    await transact(repository, lambda uow: enqueue_upload(uow, metadata, LIMITS), commit=True)
    (claim,) = await transact(repository, lambda uow: uow.media_jobs.claim(limit=1), commit=True)
    artifacts = completed_artifacts()
    assert await transact(repository, lambda uow: uow.media_jobs.track_artifacts(claim, artifacts), commit=True)
    assert await transact(repository, lambda uow: uow.media_jobs.discard(DRAFT_ID, metadata.id), commit=True)
    deleted: list[str] = []

    async def delete(object_key: str) -> None:
        deleted.append(object_key)

    while_put_is_in_flight = await cleanup_artifacts(repository, delete, limit=10)
    assert while_put_is_in_flight.attempted == 0
    assert deleted == []

    await transact(repository, lambda uow: uow.media_jobs.release_artifacts(claim, artifacts), commit=True)
    async with async_session_factory() as session:
        assert await session.scalar(select(func.count()).select_from(MediaArtifactPublicationRecord)) == 0
    after_put_stopped = await cleanup_artifacts(repository, delete, limit=10)
    assert after_put_stopped.deleted == 2
    assert set(deleted) == {artifact.object_key for artifact in artifacts}


async def test_crashed_publication_lease_expires_for_eventual_cleanup(
    async_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    repository = partial(SqlAlchemyUnitOfWork, async_session_factory, TEST_WORKER)
    metadata = upload()
    await transact(repository, lambda uow: enqueue_upload(uow, metadata, LIMITS), commit=True)
    (claim,) = await transact(repository, lambda uow: uow.media_jobs.claim(limit=1), commit=True)
    artifacts = completed_artifacts()
    assert await transact(repository, lambda uow: uow.media_jobs.track_artifacts(claim, artifacts), commit=True)
    assert await transact(repository, lambda uow: uow.media_jobs.discard(DRAFT_ID, metadata.id), commit=True)

    async def delete(_object_key: str) -> None:
        pass

    assert (await cleanup_artifacts(repository, delete, limit=10)).attempted == 0
    async with async_session_factory() as session:
        assert await session.scalar(select(func.count()).select_from(MediaArtifactPublicationRecord)) == 2
    async with async_session_factory.begin() as session:
        await session.execute(
            update(MediaArtifactPublicationRecord).values(
                created_at=func.now() - timedelta(days=2),
                expires_at=func.now() - timedelta(days=1),
            )
        )
    expired = await cleanup_artifacts(repository, delete, limit=10)
    assert expired.deleted == 2
    async with async_session_factory() as session:
        assert await session.scalar(select(func.count()).select_from(MediaArtifactPublicationRecord)) == 0


async def test_expired_publication_revokes_paused_worker_before_deleting_partial_objects(
    async_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    repository = partial(SqlAlchemyUnitOfWork, async_session_factory, TEST_WORKER)
    await transact(repository, lambda uow: enqueue_upload(uow, upload(), LIMITS), commit=True)
    (paused,) = await transact(repository, lambda uow: uow.media_jobs.claim(limit=1), commit=True)
    artifacts = completed_artifacts()
    assert await transact(repository, lambda uow: uow.media_jobs.track_artifacts(paused, artifacts), commit=True)
    async with async_session_factory.begin() as session:
        await session.execute(
            update(MediaArtifactPublicationRecord).values(
                created_at=func.now() - timedelta(days=3),
                expires_at=func.now() - timedelta(days=1),
            )
        )
    deleted: list[str] = []

    async def delete(object_key: str) -> None:
        snapshot = await transact(repository, lambda uow: uow.media_jobs.get(UPLOAD_ID))
        assert snapshot is not None
        assert snapshot.status is MediaJobStatus.PENDING
        assert snapshot.claim_token is None
        assert snapshot.attempts == 0
        deleted.append(object_key)

    cleanup = await cleanup_artifacts(repository, delete, limit=10)

    assert cleanup.deleted == 2
    assert set(deleted) == {artifact.object_key for artifact in artifacts}
    assert await transact(repository, lambda uow: uow.media_jobs.heartbeat(paused), commit=True) is False
    assert (
        await transact(repository, lambda uow: uow.media_jobs.complete(paused, artifacts, LIMITS), commit=True) is False
    )
    assert (
        await transact(repository, lambda uow: uow.media_jobs.track_artifacts(paused, artifacts), commit=True) is False
    )

    deleted.clear()
    cleanup = await cleanup_artifacts(repository, delete, limit=10)
    assert cleanup.deleted == 2
    assert set(deleted) == {artifact.object_key for artifact in artifacts}


async def test_bounded_lease_pruning_never_exposes_an_unprocessed_publisher(
    async_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    repository = partial(SqlAlchemyUnitOfWork, async_session_factory, TEST_WORKER)
    first = upload()
    second = upload(upload_id=uuid4(), source=b"second raw image")
    artifacts = completed_artifacts()
    await transact(repository, lambda uow: enqueue_upload(uow, first, LIMITS), commit=True)
    (first_claim,) = await transact(repository, lambda uow: uow.media_jobs.claim(limit=1), commit=True)
    assert await transact(repository, lambda uow: uow.media_jobs.track_artifacts(first_claim, artifacts), commit=True)
    assert (
        await transact(
            repository,
            lambda uow: uow.media_jobs.fail(first_claim, "crashed", max_attempts=1, terminal=True),
            commit=True,
        )
    ).dead
    await transact(repository, lambda uow: enqueue_upload(uow, second, LIMITS), commit=True)
    (second_claim,) = await transact(repository, lambda uow: uow.media_jobs.claim(limit=1), commit=True)
    assert await transact(repository, lambda uow: uow.media_jobs.track_artifacts(second_claim, artifacts), commit=True)
    assert (
        await transact(
            repository,
            lambda uow: uow.media_jobs.fail(second_claim, "crashed", max_attempts=1, terminal=True),
            commit=True,
        )
    ).dead
    async with async_session_factory.begin() as session:
        await session.execute(
            update(MediaArtifactPublicationRecord).values(
                created_at=func.now() - timedelta(days=3),
                expires_at=func.now() - timedelta(days=1),
            )
        )
    deleted: list[str] = []

    async def delete(object_key: str) -> None:
        deleted.append(object_key)

    # One pruning pass cannot remove both publishers' leases for these shared objects.
    assert (await cleanup_artifacts(repository, delete, limit=1)).attempted == 0
    assert deleted == []
    assert (await cleanup_artifacts(repository, delete, limit=1)).deleted == 1
    assert len(deleted) == 1


async def test_cleanup_claim_prevents_publication_while_storage_delete_is_in_flight(
    async_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    repository = partial(SqlAlchemyUnitOfWork, async_session_factory, TEST_WORKER)
    stale = upload()
    publisher = upload(upload_id=uuid4(), source=b"publisher raw image")
    artifacts = completed_artifacts()
    await transact(repository, lambda uow: enqueue_upload(uow, stale, LIMITS), commit=True)
    (stale_claim,) = await transact(repository, lambda uow: uow.media_jobs.claim(limit=1), commit=True)
    assert await transact(repository, lambda uow: uow.media_jobs.track_artifacts(stale_claim, artifacts), commit=True)
    assert (
        await transact(
            repository,
            lambda uow: uow.media_jobs.fail(stale_claim, "invalid", max_attempts=1, terminal=True),
            commit=True,
        )
    ).dead
    await transact(repository, lambda uow: uow.media_jobs.release_artifacts(stale_claim, artifacts), commit=True)
    await transact(repository, lambda uow: enqueue_upload(uow, publisher, LIMITS), commit=True)
    (publisher_claim,) = await transact(repository, lambda uow: uow.media_jobs.claim(limit=1), commit=True)
    delete_started = asyncio.Event()
    allow_delete = asyncio.Event()

    async def blocking_delete(_object_key: str) -> None:
        delete_started.set()
        await allow_delete.wait()

    cleanup_task = asyncio.create_task(cleanup_artifacts(repository, blocking_delete, limit=10))
    await asyncio.wait_for(delete_started.wait(), timeout=1)
    with pytest.raises(MediaArtifactCleanupInProgressError) as exc_info:
        await transact(repository, lambda uow: uow.media_jobs.track_artifacts(publisher_claim, artifacts), commit=True)
    assert await transact(
        repository, lambda uow: uow.media_jobs.defer(publisher_claim, until=exc_info.value.retry_at), commit=True
    )
    deferred = await transact(repository, lambda uow: uow.media_jobs.get(publisher.id))
    assert deferred is not None
    assert deferred.status is MediaJobStatus.PENDING
    assert deferred.attempts == 0
    assert deferred.available_at == exc_info.value.retry_at

    allow_delete.set()
    assert (await cleanup_task).deleted == 2
    async with async_session_factory.begin() as session:
        await session.execute(
            update(MediaProcessingJobRecord)
            .where(MediaProcessingJobRecord.upload_id == publisher.id)
            .values(available_at=func.now())
        )
    (retry,) = await transact(repository, lambda uow: uow.media_jobs.claim(limit=1), commit=True)
    assert retry.attempts == 0
    assert await transact(repository, lambda uow: uow.media_jobs.track_artifacts(retry, artifacts), commit=True)
    await transact(repository, lambda uow: uow.media_jobs.release_artifacts(retry, artifacts), commit=True)


async def test_stale_put_observed_during_delete_keeps_the_object_due_for_cleanup(
    async_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    repository = partial(SqlAlchemyUnitOfWork, async_session_factory, TEST_WORKER)
    await transact(repository, lambda uow: enqueue_upload(uow, upload(), LIMITS), commit=True)
    (stale_claim,) = await transact(repository, lambda uow: uow.media_jobs.claim(limit=1), commit=True)
    artifacts = completed_artifacts()
    assert await transact(repository, lambda uow: uow.media_jobs.track_artifacts(stale_claim, artifacts), commit=True)
    assert (
        await transact(
            repository,
            lambda uow: uow.media_jobs.fail(stale_claim, "invalid", max_attempts=1, terminal=True),
            commit=True,
        )
    ).dead
    await transact(repository, lambda uow: uow.media_jobs.release_artifacts(stale_claim, artifacts), commit=True)
    delete_started = asyncio.Event()
    allow_delete = asyncio.Event()

    async def blocking_delete(_object_key: str) -> None:
        delete_started.set()
        await allow_delete.wait()

    cleanup_task = asyncio.create_task(cleanup_artifacts(repository, blocking_delete, limit=10))
    await asyncio.wait_for(delete_started.wait(), timeout=1)
    assert (
        await transact(repository, lambda uow: uow.media_jobs.track_artifacts(stale_claim, artifacts), commit=True)
        is False
    )
    allow_delete.set()
    assert (await cleanup_task).deleted == 2

    async with async_session_factory() as session:
        objects = tuple((await session.scalars(select(MediaArtifactObjectRecord))).all())
    assert all(row.deleted_at is None for row in objects)
    assert all(row.cleanup_claim_token is None for row in objects)
    assert (await cleanup_artifacts(repository, lambda _key: asyncio.sleep(0), limit=10)).deleted == 2


async def test_reconciliation_refreshes_tombstones_older_than_artifacts(
    async_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    repository = partial(SqlAlchemyUnitOfWork, async_session_factory, TEST_WORKER)
    await transact(repository, lambda uow: enqueue_upload(uow, upload(), LIMITS), commit=True)
    (_claim,) = await transact(repository, lambda uow: uow.media_jobs.claim(limit=1), commit=True)
    artifacts = completed_artifacts()
    assert await transact(repository, lambda uow: uow.media_jobs.track_artifacts(_claim, artifacts), commit=True)
    # A lifecycle row must exist; reconciliation can still revive an older tombstone.
    async with async_session_factory.begin() as session:
        await session.execute(sql_delete(MediaArtifactPublicationRecord))
        await session.execute(update(MediaArtifactObjectRecord).values(deleted_at=Instant.now().subtract(hours=1)))
        await session.execute(
            update(MediaProcessingJobRecord)
            .where(MediaProcessingJobRecord.upload_id == UPLOAD_ID)
            .values(
                status=MediaJobStatus.COMPLETED,
                claimed_at=None,
                claim_token=None,
                completed_at=func.now(),
            )
        )
        session.add_all(
            MediaArtifactRecord(
                upload_id=UPLOAD_ID,
                role=artifact.role,
                object_key=artifact.object_key,
                content_type=artifact.content_type,
                byte_size=artifact.byte_size,
                sha256=artifact.sha256,
                width=artifact.width,
                height=artifact.height,
            )
            for artifact in artifacts
        )
    deleted: list[str] = []

    async def delete(object_key: str) -> None:
        deleted.append(object_key)

    reconciled = await cleanup_artifacts(repository, delete, limit=10)
    assert reconciled.attempted == 0
    assert deleted == []
    async with async_session_factory() as session:
        objects = tuple((await session.scalars(select(MediaArtifactObjectRecord))).all())
    assert {row.object_key for row in objects} == {artifact.object_key for artifact in artifacts}
    assert all(row.available_at > Instant.now().add(hours=47) for row in objects)

    assert await transact(repository, lambda uow: uow.media_jobs.discard(DRAFT_ID, UPLOAD_ID), commit=True)
    assert (await cleanup_artifacts(repository, delete, limit=10)).attempted == 0
    async with async_session_factory.begin() as session:
        await session.execute(update(MediaArtifactObjectRecord).values(available_at=func.now()))
    assert (await cleanup_artifacts(repository, delete, limit=10)).deleted == 2
    assert set(deleted) == {artifact.object_key for artifact in artifacts}


async def test_retry_backoff_then_dead_state_and_raw_cleanup_acknowledgment(
    async_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    repository = partial(SqlAlchemyUnitOfWork, async_session_factory, TEST_WORKER)
    await transact(repository, lambda uow: enqueue_upload(uow, upload(), LIMITS), commit=True)
    (first,) = await transact(repository, lambda uow: uow.media_jobs.claim(limit=1), commit=True)

    failure = await transact(
        repository, lambda uow: uow.media_jobs.fail(first, "transient", max_attempts=2, terminal=False), commit=True
    )
    assert (failure.applied, failure.dead) == (True, False)
    pending = await transact(repository, lambda uow: uow.media_jobs.get(UPLOAD_ID))
    assert pending is not None
    assert pending.status is MediaJobStatus.PENDING
    assert pending.attempts == 1

    async with async_session_factory.begin() as session:
        await session.execute(
            update(MediaProcessingJobRecord)
            .where(MediaProcessingJobRecord.upload_id == UPLOAD_ID)
            .values(available_at=func.now())
        )
    (second,) = await transact(repository, lambda uow: uow.media_jobs.claim(limit=1), commit=True)
    failure = await transact(
        repository, lambda uow: uow.media_jobs.fail(second, "still broken", max_attempts=2, terminal=False), commit=True
    )
    assert (failure.applied, failure.dead) == (True, True)

    dead = await transact(repository, lambda uow: uow.media_jobs.get(UPLOAD_ID))
    assert dead is not None
    assert dead.status is MediaJobStatus.DEAD
    assert dead.dead_at is not None
    assert dead.last_error == "still broken"
    (source,) = await transact(repository, lambda uow: uow.media_jobs.terminal_sources(limit=10))
    assert source.upload_id == UPLOAD_ID
    assert await transact(repository, lambda uow: uow.media_jobs.mark_source_deleted(source), commit=True) is True
    assert await transact(repository, lambda uow: uow.media_jobs.terminal_sources(limit=10)) == ()
    cleaned = await transact(repository, lambda uow: uow.media_jobs.get(UPLOAD_ID))
    assert cleaned is not None
    assert cleaned.upload.raw_deleted_at is not None


async def test_draft_capacity_and_discard_are_serialized(
    async_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    repository = partial(SqlAlchemyUnitOfWork, async_session_factory, TEST_WORKER)
    limits = MediaLimits(max_images=1)
    first = upload()
    second = upload(upload_id=uuid4(), source=b"second")

    await transact(repository, lambda uow: enqueue_upload(uow, first, limits), commit=True)
    with pytest.raises(MediaLimitExceededError):
        await transact(repository, lambda uow: enqueue_upload(uow, second, limits), commit=True)

    assert await transact(repository, lambda uow: uow.media_jobs.discard(DRAFT_ID, first.id), commit=True)
    assert (await transact(repository, lambda uow: enqueue_upload(uow, second, limits), commit=True)).created
    snapshots = await transact(repository, lambda uow: uow.media_jobs.list_for_draft(DRAFT_ID))
    assert {snapshot.upload.id: snapshot.status for snapshot in snapshots} == {
        first.id: MediaJobStatus.DISCARDED,
        second.id: MediaJobStatus.PENDING,
    }
    assert tuple(await transact(repository, lambda uow: uow.media_jobs.terminal_sources(limit=10))) == (
        TerminalMediaSource(first.id, first.source_object_key),
    )


@pytest.mark.parametrize("status", [DraftStatus.PROCESSING, DraftStatus.SUBMITTED, DraftStatus.EXPIRED])
async def test_real_submission_draft_lifecycle_fences_new_media_and_discard(
    async_session_factory: async_sessionmaker[AsyncSession],
    status: DraftStatus,
) -> None:
    repository = partial(SqlAlchemyUnitOfWork, async_session_factory, TEST_WORKER)
    first = upload()
    await transact(repository, lambda uow: enqueue_upload(uow, first, LIMITS), commit=True)
    async with async_session_factory.begin() as session:
        await session.execute(update(SubmissionDraft).where(SubmissionDraft.id == DRAFT_ID).values(status=status))

    replay = await transact(repository, lambda uow: enqueue_upload(uow, first, LIMITS), commit=True)
    assert replay.created is False
    with pytest.raises(MediaDraftStateConflictError) as enqueue_error:
        await transact(
            repository,
            lambda uow: enqueue_upload(uow, upload(upload_id=uuid4(), source=b"new"), LIMITS),
            commit=True,
        )
    with pytest.raises(MediaDraftStateConflictError) as discard_error:
        await transact(repository, lambda uow: uow.media_jobs.discard(DRAFT_ID, first.id), commit=True)

    assert enqueue_error.value.public_context == {"reason": "draft_state", "status": status.value}
    assert discard_error.value.public_context == {"reason": "draft_state", "status": status.value}
    snapshot = await transact(repository, lambda uow: uow.media_jobs.get(first.id))
    assert snapshot is not None
    assert snapshot.status is MediaJobStatus.PENDING


async def test_delete_tombstones_media_and_post_delete_mutations_fail_closed(
    async_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    media = partial(SqlAlchemyUnitOfWork, async_session_factory, TEST_WORKER)
    drafts = partial(SqlAlchemyUnitOfWork, async_session_factory, TEST_WORKER)
    metadata = upload()
    await transact(media, lambda uow: enqueue_upload(uow, metadata, LIMITS), commit=True)
    async with async_session_factory() as session:
        draft = await session.get_one(SubmissionDraft, DRAFT_ID)
        authority = MediaDraftUploadAuthorization(draft.owner_account_id, draft.revision)

    assert (
        await transact(
            drafts, lambda uow: uow.submission_drafts.delete_owned(DRAFT_ID, authority.owner_account_id), commit=True
        )
        is True
    )

    snapshot = await transact(media, lambda uow: uow.media_jobs.get(metadata.id))
    assert snapshot is not None
    assert snapshot.status is MediaJobStatus.DISCARDED
    assert tuple(await transact(media, lambda uow: uow.media_jobs.terminal_sources(limit=10))) == (
        TerminalMediaSource(metadata.id, metadata.source_object_key),
    )
    with pytest.raises(MediaDraftNotFoundError):
        await transact(
            media,
            lambda uow: uow.media_jobs.enqueue(
                upload(upload_id=uuid4(), source=b"new"), LIMITS, authorization=authority
            ),
            commit=True,
        )
    with pytest.raises(MediaDraftNotFoundError):
        await transact(media, lambda uow: uow.media_jobs.discard(DRAFT_ID, metadata.id), commit=True)


async def test_concurrent_delete_and_enqueue_never_leave_live_or_untracked_media(
    async_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    media = partial(SqlAlchemyUnitOfWork, async_session_factory, TEST_WORKER)
    drafts = partial(SqlAlchemyUnitOfWork, async_session_factory, TEST_WORKER)
    metadata = upload()
    async with async_session_factory() as session:
        draft = await session.get_one(SubmissionDraft, DRAFT_ID)
        authority = MediaDraftUploadAuthorization(draft.owner_account_id, draft.revision)

    # Deletion must settle even if enqueue loses the race and raises a missing-draft error.
    enqueue_result, delete_result = await asyncio.gather(
        transact(media, lambda uow: uow.media_jobs.enqueue(metadata, LIMITS, authorization=authority), commit=True),
        transact(
            drafts, lambda uow: uow.submission_drafts.delete_owned(DRAFT_ID, authority.owner_account_id), commit=True
        ),
        return_exceptions=True,
    )

    assert delete_result is True
    if isinstance(enqueue_result, BaseException):
        assert isinstance(enqueue_result, MediaDraftNotFoundError)
        assert await transact(media, lambda uow: uow.media_jobs.get(metadata.id)) is None
    else:
        assert enqueue_result.created is True
        snapshot = await transact(media, lambda uow: uow.media_jobs.get(metadata.id))
        assert snapshot is not None
        assert snapshot.status is MediaJobStatus.DISCARDED


async def test_deleting_completed_media_retains_normalized_keys_in_tombstone(
    async_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    media = partial(SqlAlchemyUnitOfWork, async_session_factory, TEST_WORKER)
    drafts = partial(SqlAlchemyUnitOfWork, async_session_factory, TEST_WORKER)
    metadata = upload()
    await transact(media, lambda uow: enqueue_upload(uow, metadata, LIMITS), commit=True)
    (claim,) = await transact(media, lambda uow: uow.media_jobs.claim(limit=1), commit=True)
    artifacts = completed_artifacts()
    assert await transact(media, lambda uow: uow.media_jobs.complete(claim, artifacts, LIMITS), commit=True) is True
    async with async_session_factory() as session:
        account_id = await session.scalar(
            select(SubmissionDraft.owner_account_id).where(SubmissionDraft.id == DRAFT_ID)
        )
    assert account_id is not None

    assert (
        await transact(drafts, lambda uow: uow.submission_drafts.delete_owned(DRAFT_ID, account_id), commit=True)
        is True
    )

    snapshot = await transact(media, lambda uow: uow.media_jobs.get(metadata.id))
    assert snapshot is not None
    assert snapshot.status is MediaJobStatus.DISCARDED
    assert {artifact.object_key for artifact in snapshot.artifacts} == {artifact.object_key for artifact in artifacts}


async def test_deleting_one_draft_keeps_objects_referenced_by_another_draft(
    async_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    media = partial(SqlAlchemyUnitOfWork, async_session_factory, TEST_WORKER)
    drafts = partial(SqlAlchemyUnitOfWork, async_session_factory, TEST_WORKER)
    await create_submission_draft(async_session_factory, draft_id=OTHER_DRAFT_ID)
    first = upload()
    second = upload(upload_id=uuid4(), draft_id=OTHER_DRAFT_ID, source=b"second-source")
    artifacts = completed_artifacts()
    await transact(media, lambda uow: enqueue_upload(uow, first, LIMITS), commit=True)
    await transact(media, lambda uow: enqueue_upload(uow, second, LIMITS), commit=True)
    first_claim, second_claim = await transact(media, lambda uow: uow.media_jobs.claim(limit=2), commit=True)
    claims = {claim.upload.id: claim for claim in (first_claim, second_claim)}
    assert await transact(media, lambda uow: uow.media_jobs.complete(claims[first.id], artifacts, LIMITS), commit=True)
    assert await transact(media, lambda uow: uow.media_jobs.complete(claims[second.id], artifacts, LIMITS), commit=True)
    async with async_session_factory() as session:
        account_id = await session.scalar(
            select(SubmissionDraft.owner_account_id).where(SubmissionDraft.id == DRAFT_ID)
        )
    assert account_id is not None

    assert await transact(drafts, lambda uow: uow.submission_drafts.delete_owned(DRAFT_ID, account_id), commit=True)
    deleted: list[str] = []

    async def delete(object_key: str) -> None:
        deleted.append(object_key)

    cleanup = await cleanup_artifacts(media, delete, limit=10)
    retained = await transact(media, lambda uow: uow.media_jobs.get(second.id))

    assert cleanup.attempted == 0
    assert deleted == []
    assert retained is not None
    assert retained.status is MediaJobStatus.COMPLETED
    assert {artifact.object_key for artifact in retained.artifacts} == {artifact.object_key for artifact in artifacts}


class CleanupArtifacts(LocalArtifactStore):
    """Route deletion to the test callback without touching object storage."""

    def __init__(self, directory: Path, delete: Callable[[str], Awaitable[None]]) -> None:
        super().__init__(directory)
        self._delete = delete

    @override
    async def delete(self, key: str) -> None:
        await self._delete(key)


async def cleanup_artifacts(
    factory: UnitOfWorkFactory[SqlAlchemyUnitOfWork], delete: Callable[[str], Awaitable[None]], *, limit: int
) -> MediaArtifactCleanupOutcome:
    with TemporaryDirectory() as directory:
        service = MediaProcessingJobService(
            CleanupArtifacts(Path(directory), delete), uow_factory=factory, actor=WorkerActor(worker_name="test-worker")
        )
        return await service.cleanup_artifacts(limit=limit)
