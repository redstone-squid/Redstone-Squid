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
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from whenever import Instant

from squid.bootstrap.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.accounts.models import Account
from squid.core.actors import WorkerActor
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
    StoredMediaArtifact,
    TerminalMediaSource,
)
from squid.core.media.domain import MediaKind, MediaLimits
from squid.core.media.domain.jobs import MediaArtifactRole, MediaJobStatus
from squid.core.media.errors import (
    MediaDraftNotFoundError,
)
from squid.core.media.models import (
    MediaArtifactObjectRecord,
    MediaArtifactPublicationRecord,
    MediaProcessingJobRecord,
)
from squid.core.submissions.domain import DraftStatus
from squid.core.submissions.models.entities import SubmissionDraft
from squid.core.unit_of_work import UnitOfWorkFactory
from tests.support.database import TEST_WORKER
from tests.support.unit_of_work import transact

pytestmark = pytest.mark.asyncio

DRAFT_ID = UUID("84ab2da9-c27e-4d37-98c6-973bcc92f5e4")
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
    assert metadata.draft_id is not None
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
