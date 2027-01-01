"""Durable media job service and runner behavior."""

import asyncio
import hashlib
import threading
from collections.abc import Collection, Sequence
from copy import copy
from dataclasses import dataclass, replace
from functools import partial
from pathlib import Path
from typing import override
from uuid import UUID, uuid4

import pytest
from anyio import CancelScope, Event, create_task_group, fail_after, sleep
from whenever import Instant

import squid.core.media.application.jobs as media_jobs
from squid.core.actors import WorkerActor
from squid.core.artifacts import ArtifactMetadata
from squid.core.media.application.commands import MediaProcessingRequest
from squid.core.media.application.jobs import (
    MEDIA_JOB_HEARTBEAT_INTERVAL_SECONDS,
    ArtifactCleanupClaim,
    ClaimedMediaJob,
    MediaDraftUploadAuthorization,
    MediaEnqueueOutcome,
    MediaJobFailureOutcome,
    MediaJobSnapshot,
    MediaProcessingJobRunner,
    MediaProcessingJobService,
    MediaStorageCleanup,
    MediaUploadConflictError,
    MediaUploadMetadata,
    MediaUploadSubmission,
    StagedMediaUploadSubmission,
    StoredMediaArtifact,
    TerminalMediaSource,
)
from squid.core.media.application.models import MediaProcessingResult
from squid.core.media.application.services import MediaProcessingService
from squid.core.media.domain import (
    MediaArtifact,
    MediaBatchTotals,
    MediaKind,
    MediaLimits,
    MediaProbe,
    MediaProcessingAction,
    MediaProcessingReport,
)
from squid.core.media.domain.jobs import MediaJobStatus, OriginalState
from squid.core.media.errors import (
    InvalidMediaError,
    MediaFailureReason,
    MediaLimitExceededError,
)
from tests.support.database import TEST_WORKER
from tests.support.unit_of_work import PublishingFakeUnitOfWork

NOW = Instant.parse_iso("2026-08-11T12:00:00Z")
DRAFT_ID = UUID("84ab2da9-c27e-4d37-98c6-973bcc92f5e4")
AUTHORIZATION = MediaDraftUploadAuthorization(owner_account_id=1, draft_revision=0)
UPLOAD_ID = UUID("75043a53-05ae-4097-bbf4-4eae1d6b088c")


class MemoryArtifacts:
    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}
        self.content_types: dict[str, str] = {}

    async def put(self, key: str, data: bytes, *, content_type: str) -> ArtifactMetadata:
        self.objects[key] = data
        self.content_types[key] = content_type
        return ArtifactMetadata(len(data), hashlib.sha256(data).hexdigest())

    async def put_path(
        self,
        key: str,
        source: Path,
        *,
        content_type: str,
        max_bytes: int,
    ) -> ArtifactMetadata:
        data = source.read_bytes()
        if len(data) > max_bytes:
            raise ValueError
        return await self.put(key, data, content_type=content_type)

    async def get(self, key: str, *, max_bytes: int) -> bytes | None:
        data = self.objects.get(key)
        if data is not None and len(data) > max_bytes:
            raise ValueError
        return data

    async def get_path(self, key: str, destination: Path, *, max_bytes: int) -> ArtifactMetadata | None:
        data = await self.get(key, max_bytes=max_bytes)
        if data is None:
            return None
        destination.write_bytes(data)
        return ArtifactMetadata(len(data), hashlib.sha256(data).hexdigest())

    async def stat(self, key: str) -> ArtifactMetadata | None:
        data = self.objects.get(key)
        return None if data is None else ArtifactMetadata(len(data), hashlib.sha256(data).hexdigest())

    async def delete(self, key: str) -> None:
        self.objects.pop(key, None)
        self.content_types.pop(key, None)

    async def aclose(self) -> None:
        pass


@dataclass(slots=True)
class _JobState:
    upload: MediaUploadMetadata
    status: MediaJobStatus = MediaJobStatus.PENDING
    available_at: Instant = NOW
    attempts: int = 0
    claim_token: UUID | None = None
    claimed_at: Instant | None = None
    completed_at: Instant | None = None
    dead_at: Instant | None = None
    discarded_at: Instant | None = None
    last_error: str | None = None
    artifacts: tuple[StoredMediaArtifact, ...] = ()


class MemoryMediaJobs:
    """Job-state fake for service tests; claims do not model availability times, lease expiry, or locks."""

    def __init__(self) -> None:
        self.states: dict[UUID, _JobState] = {}
        self.artifact_objects: dict[str, bool] = {}
        self.artifact_publications: set[tuple[str, UUID, UUID]] = set()
        self.heartbeat_calls = 0
        self.artifact_cleanup_calls = 0

    async def stage_source(self, upload: MediaUploadMetadata) -> None:
        self.artifact_objects[upload.source_object_key] = False

    async def finish_source_staging(self, object_key: str) -> None:
        del self.artifact_objects[object_key]

    async def enqueue(
        self,
        upload: MediaUploadMetadata,
        limits: MediaLimits,
        *,
        authorization: MediaDraftUploadAuthorization,
    ) -> MediaEnqueueOutcome:
        del authorization
        existing = self.states.get(upload.id)
        if existing is not None:
            if (
                replace(
                    existing.upload, source_object_key=upload.source_object_key, created_at=None, raw_deleted_at=None
                )
                != upload
            ):
                raise MediaUploadConflictError(upload.id)
            return MediaEnqueueOutcome(created=False, status=existing.status)
        totals = MediaBatchTotals(
            image_count=sum(
                state.upload.kind is MediaKind.IMAGE and state.status is not MediaJobStatus.DISCARDED
                for state in self.states.values()
            )
            + int(upload.kind is MediaKind.IMAGE),
            video_count=sum(
                state.upload.kind is MediaKind.VIDEO and state.status is not MediaJobStatus.DISCARDED
                for state in self.states.values()
            )
            + int(upload.kind is MediaKind.VIDEO),
            source_bytes=sum(
                state.upload.source_byte_size
                for state in self.states.values()
                if state.status not in {MediaJobStatus.DEAD, MediaJobStatus.DISCARDED}
            )
            + upload.source_byte_size,
        )
        if violations := limits.batch_violations(totals):
            raise MediaLimitExceededError(violations)
        self.states[upload.id] = _JobState(replace(upload, created_at=NOW))
        return MediaEnqueueOutcome(created=True, status=MediaJobStatus.PENDING)

    async def get(self, upload_id: UUID) -> MediaJobSnapshot | None:
        state = self.states.get(upload_id)
        if state is None:
            return None
        return MediaJobSnapshot(
            upload=state.upload,
            status=state.status,
            attempts=state.attempts,
            available_at=state.available_at,
            claimed_at=state.claimed_at,
            claim_token=state.claim_token,
            completed_at=state.completed_at,
            dead_at=state.dead_at,
            discarded_at=state.discarded_at,
            last_error=state.last_error,
            artifacts=state.artifacts,
        )

    async def list_for_draft(self, draft_id: UUID) -> tuple[MediaJobSnapshot, ...]:
        snapshots = [await self.get(upload_id) for upload_id in self.states]
        return tuple(
            snapshot for snapshot in snapshots if snapshot is not None and snapshot.upload.draft_id == draft_id
        )

    async def attach(self, source_id: UUID, target_id: UUID, upload_id: UUID, limits: MediaLimits) -> bool:
        raise NotImplementedError

    async def queue_originals(self, limits: MediaLimits) -> int:
        raise NotImplementedError

    async def original_states(self, attachment_ids: Collection[str], limits: MediaLimits) -> dict[str, OriginalState]:
        raise NotImplementedError

    async def attach_original(self, draft_id: UUID, attachment_id: str, limits: MediaLimits, *, editing: bool) -> UUID:
        raise NotImplementedError

    async def discard(self, draft_id: UUID, upload_id: UUID) -> bool:
        state = self.states.get(upload_id)
        if state is None or state.upload.draft_id != draft_id:
            return False
        state.status = MediaJobStatus.DISCARDED
        state.claim_token = None
        state.claimed_at = None
        state.completed_at = None
        state.dead_at = None
        state.discarded_at = NOW
        return True

    async def claim(self, *, limit: int) -> tuple[ClaimedMediaJob, ...]:
        claimed: list[ClaimedMediaJob] = []
        for state in self.states.values():
            if state.status is not MediaJobStatus.PENDING or len(claimed) >= limit:
                continue
            token = uuid4()
            state.status = MediaJobStatus.CLAIMED
            state.claim_token = token
            state.claimed_at = NOW
            claimed.append(ClaimedMediaJob(state.upload, state.attempts, NOW, token))
        return tuple(claimed)

    async def heartbeat(self, job: ClaimedMediaJob) -> bool:
        self.heartbeat_calls += 1
        state = self.states[job.upload.id]
        if state.status is not MediaJobStatus.CLAIMED or state.claim_token != job.claim_token:
            return False
        state.claimed_at = NOW
        return True

    async def defer(self, job: ClaimedMediaJob, *, until: Instant) -> bool:
        state = self.states[job.upload.id]
        if state.status is not MediaJobStatus.CLAIMED or state.claim_token != job.claim_token:
            return False
        state.status = MediaJobStatus.PENDING
        state.available_at = until
        state.claim_token = None
        state.claimed_at = None
        state.last_error = "artifact_cleanup_in_progress"
        self.artifact_publications = {
            publication
            for publication in self.artifact_publications
            if publication[1:] != (job.upload.id, job.claim_token)
        }
        return True

    async def complete(
        self,
        job: ClaimedMediaJob,
        artifacts: Sequence[StoredMediaArtifact],
        limits: MediaLimits,
    ) -> bool:
        del limits
        state = self.states[job.upload.id]
        if state.status is not MediaJobStatus.CLAIMED or state.claim_token != job.claim_token:
            return False
        state.status = MediaJobStatus.COMPLETED
        state.claim_token = None
        state.claimed_at = None
        state.completed_at = NOW
        state.artifacts = tuple(artifacts)
        return True

    async def fail(
        self,
        job: ClaimedMediaJob,
        error: str,
        *,
        max_attempts: int,
        terminal: bool,
    ) -> MediaJobFailureOutcome:
        state = self.states[job.upload.id]
        if state.status is not MediaJobStatus.CLAIMED or state.claim_token != job.claim_token:
            return MediaJobFailureOutcome(applied=False, dead=False)
        state.attempts += 1
        dead = terminal or state.attempts >= max_attempts
        state.status = MediaJobStatus.DEAD if dead else MediaJobStatus.PENDING
        state.claim_token = None
        state.claimed_at = None
        state.dead_at = NOW if dead else None
        state.discarded_at = None
        state.last_error = error
        return MediaJobFailureOutcome(applied=True, dead=dead)

    async def terminal_sources(self, *, limit: int) -> tuple[TerminalMediaSource, ...]:
        return tuple(
            TerminalMediaSource(state.upload.id, state.upload.source_object_key)
            for state in self.states.values()
            if state.status in {MediaJobStatus.COMPLETED, MediaJobStatus.DEAD, MediaJobStatus.DISCARDED}
            and state.upload.raw_deleted_at is None
        )[:limit]

    async def mark_source_deleted(self, source: TerminalMediaSource) -> bool:
        state = self.states[source.upload_id]
        if state.upload.raw_deleted_at is not None:
            return False
        state.upload = replace(state.upload, raw_deleted_at=NOW)
        return True

    async def track_artifacts(
        self,
        job: ClaimedMediaJob,
        artifacts: Sequence[StoredMediaArtifact],
    ) -> bool:
        state = self.states[job.upload.id]
        current = state.status is MediaJobStatus.CLAIMED and state.claim_token == job.claim_token
        for artifact in artifacts:
            self.artifact_objects[artifact.object_key] = False
            if current:
                self.artifact_publications.add((artifact.object_key, job.upload.id, job.claim_token))
        return current

    async def release_artifacts(
        self,
        job: ClaimedMediaJob,
        artifacts: Sequence[StoredMediaArtifact],
    ) -> None:
        for artifact in artifacts:
            self.artifact_publications.discard((artifact.object_key, job.upload.id, job.claim_token))

    async def claim_artifact_cleanup(self, *, limit: int) -> tuple[ArtifactCleanupClaim, ...]:
        self.artifact_cleanup_calls += 1
        referenced = {
            artifact.object_key
            for state in self.states.values()
            if state.status is not MediaJobStatus.DISCARDED
            for artifact in state.artifacts
        }
        candidates = [
            key
            for key, deleted in self.artifact_objects.items()
            if not deleted
            and key not in referenced
            and not any(publication[0] == key for publication in self.artifact_publications)
        ][:limit]
        return tuple(ArtifactCleanupClaim(key, uuid4()) for key in candidates)

    async def resolve_artifact_cleanup(self, resolutions: Sequence[tuple[ArtifactCleanupClaim, str | None]]) -> None:
        for claim, error in resolutions:
            if error is None:
                self.artifact_objects[claim.object_key] = True


class DiscardingCompletionMediaJobs(MemoryMediaJobs):
    """Simulate a discard that wins just before the runner records completion."""

    @override
    async def complete(
        self,
        job: ClaimedMediaJob,
        artifacts: Sequence[StoredMediaArtifact],
        limits: MediaLimits,
    ) -> bool:
        del artifacts, limits
        state = self.states[job.upload.id]
        state.status = MediaJobStatus.DISCARDED
        state.claim_token = None
        state.claimed_at = None
        state.discarded_at = NOW
        return False


class WritingProcessor:
    """Write predictable output and poster bytes so publication and cleanup use real local files."""

    def __init__(self, kind: MediaKind, *, failure: Exception | None = None) -> None:
        self.kind = kind
        self.failure = failure
        self.seen_directories: list[Path] = []

    async def probe(self, source_path: Path) -> MediaProbe:
        self.seen_directories.append(source_path.parent)
        if self.failure is not None:
            raise self.failure
        if self.kind is MediaKind.IMAGE:
            return MediaProbe(("jpeg",), "mjpeg", 2, 2, 0, 1, None)
        return MediaProbe(("mp4",), "h264", 2, 2, 30, 1, 1_000, audio_codec="aac", frame_count=30)

    async def process(
        self,
        request: MediaProcessingRequest,
        *,
        probe: MediaProbe,
        source_bytes: int,
        limits: MediaLimits,
    ) -> MediaProcessingResult:
        del limits
        output = b"normalized-video" if self.kind is MediaKind.VIDEO else b"normalized-image"
        request.output_path.write_bytes(output)
        output_probe = MediaProbe(
            ("mp4",) if self.kind is MediaKind.VIDEO else ("png",),
            "h264" if self.kind is MediaKind.VIDEO else "png",
            2,
            2,
            30 if self.kind is MediaKind.VIDEO else 0,
            1,
            1_000 if self.kind is MediaKind.VIDEO else None,
            audio_codec="aac" if self.kind is MediaKind.VIDEO else None,
            frame_count=30 if self.kind is MediaKind.VIDEO else None,
        )
        output_artifact = MediaArtifact(
            "video/mp4" if self.kind is MediaKind.VIDEO else "image/png",
            len(output),
            hashlib.sha256(output).hexdigest(),
            2,
            2,
        )
        poster_artifact = None
        if request.poster_path is not None:
            poster = b"poster"
            request.poster_path.write_bytes(poster)
            poster_artifact = MediaArtifact(
                "image/jpeg",
                len(poster),
                hashlib.sha256(poster).hexdigest(),
                2,
                2,
            )
        report = MediaProcessingReport(
            kind=self.kind,
            source_bytes=source_bytes,
            input_probe=probe,
            output_probe=output_probe,
            output=output_artifact,
            poster=poster_artifact,
            actions=(
                MediaProcessingAction.VIDEO_TRANSCODED
                if self.kind is MediaKind.VIDEO
                else MediaProcessingAction.IMAGE_REENCODED,
            ),
        )
        return MediaProcessingResult(request.output_path, request.poster_path, report)

    async def discard(self, result: MediaProcessingResult) -> None:
        result.output_path.unlink(missing_ok=True)
        if result.poster_path is not None:
            result.poster_path.unlink(missing_ok=True)

    async def aclose(self) -> None:
        pass


def make_runner(
    jobs: MediaProcessingJobService,
    artifacts: MemoryArtifacts,
    processor: WritingProcessor,
    working_directory: Path,
    *,
    heartbeat_interval_seconds: float = MEDIA_JOB_HEARTBEAT_INTERVAL_SECONDS,
) -> partial[MediaProcessingJobRunner]:
    return partial(
        MediaProcessingJobRunner,
        jobs,
        artifacts,
        MediaProcessingService(processor),
        working_directory=working_directory,
        heartbeat_interval_seconds=heartbeat_interval_seconds,
    )


class BlockingProcessor(WritingProcessor):
    def __init__(self, kind: MediaKind) -> None:
        super().__init__(kind)
        self.started = asyncio.Event()
        self.resume = asyncio.Event()

    @override
    async def process(
        self,
        request: MediaProcessingRequest,
        *,
        probe: MediaProbe,
        source_bytes: int,
        limits: MediaLimits,
    ) -> MediaProcessingResult:
        self.started.set()
        await self.resume.wait()
        return await super().process(request, probe=probe, source_bytes=source_bytes, limits=limits)


async def test_submit_is_retry_safe_and_does_not_overwrite_conflicting_source() -> None:
    artifacts = MemoryArtifacts()
    repository = MemoryMediaJobs()
    jobs = MediaProcessingJobService(
        artifacts, uow_factory=partial(MediaScope, repository), actor=WorkerActor(worker_name="test-worker")
    )
    submission = MediaUploadSubmission(
        draft_id=DRAFT_ID,
        kind=MediaKind.IMAGE,
        source=b"image",
        source_content_type="image/jpeg",
        upload_id=UPLOAD_ID,
    )

    assert await jobs.submit(submission, authorization=AUTHORIZATION) == UPLOAD_ID
    assert await jobs.submit(submission, authorization=AUTHORIZATION) == UPLOAD_ID
    original = await jobs.get(UPLOAD_ID)
    assert original is not None
    original_key = original.upload.source_object_key

    with pytest.raises(MediaUploadConflictError):
        await jobs.submit(replace(submission, source=b"different"), authorization=AUTHORIZATION)

    assert artifacts.objects[original_key] == b"image"
    assert all(data != b"different" for data in artifacts.objects.values())


async def test_submit_staged_cancellation_settles_metadata_reader_before_returning(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    jobs = MediaProcessingJobService(
        MemoryArtifacts(),
        uow_factory=partial(MediaScope, MemoryMediaJobs()),
        actor=WorkerActor(worker_name="test-worker"),
    )
    source = tmp_path / "source"
    source.write_bytes(b"image")
    # Hold the thread reader open so cancellation cannot safely release the caller's source file yet.
    started = threading.Event()
    release = threading.Event()
    real_metadata = media_jobs._staged_source_metadata

    def blocking_metadata(path: Path, max_bytes: int) -> tuple[int, str]:
        started.set()
        if not release.wait(timeout=5):
            msg = "test did not release the staged metadata reader"
            raise TimeoutError(msg)
        return real_metadata(path, max_bytes)

    monkeypatch.setattr(media_jobs, "_staged_source_metadata", blocking_metadata)
    cancel_scope = CancelScope()
    settled = Event()

    async def submit() -> None:
        try:
            with cancel_scope:
                await jobs.submit_staged(
                    StagedMediaUploadSubmission(
                        draft_id=DRAFT_ID,
                        kind=MediaKind.IMAGE,
                        source_path=source,
                        source_content_type="image/jpeg",
                    ),
                    authorization=AUTHORIZATION,
                )
        finally:
            settled.set()

    async with create_task_group() as tasks:
        tasks.start_soon(submit)
        with fail_after(2):
            while not started.is_set():
                await sleep(0)

        cancel_scope.cancel()
        await sleep(0)
        assert not settled.is_set()
        release.set()
        await settled.wait()


async def test_draft_capacity_is_reserved_atomically_and_discard_releases_it() -> None:
    artifacts = MemoryArtifacts()
    repository = MemoryMediaJobs()
    jobs = MediaProcessingJobService(
        artifacts,
        limits=MediaLimits(max_images=1),
        uow_factory=partial(MediaScope, repository),
        actor=WorkerActor(worker_name="test-worker"),
    )
    first_id = await jobs.submit(
        MediaUploadSubmission(
            draft_id=DRAFT_ID,
            kind=MediaKind.IMAGE,
            source=b"first",
            source_content_type="image/png",
        ),
        authorization=AUTHORIZATION,
    )

    with pytest.raises(MediaLimitExceededError) as exc_info:
        await jobs.submit(
            MediaUploadSubmission(
                draft_id=DRAFT_ID,
                kind=MediaKind.IMAGE,
                source=b"second",
                source_content_type="image/png",
            ),
            authorization=AUTHORIZATION,
        )
    assert exc_info.value.violations[0].measure.value == "image_count"
    assert all(data != b"second" for data in artifacts.objects.values())

    assert await jobs.discard(DRAFT_ID, first_id)
    second_id = await jobs.submit(
        MediaUploadSubmission(
            draft_id=DRAFT_ID,
            kind=MediaKind.IMAGE,
            source=b"second",
            source_content_type="image/png",
        ),
        authorization=AUTHORIZATION,
    )
    snapshots = await jobs.list_for_draft(DRAFT_ID)
    assert {snapshot.upload.id for snapshot in snapshots} == {first_id, second_id}
    assert next(snapshot for snapshot in snapshots if snapshot.upload.id == first_id).status is MediaJobStatus.DISCARDED


async def test_runner_heartbeats_while_processing_is_still_running(tmp_path: Path) -> None:
    artifacts = MemoryArtifacts()
    repository = MemoryMediaJobs()
    jobs = MediaProcessingJobService(
        artifacts, uow_factory=partial(MediaScope, repository), actor=WorkerActor(worker_name="test-worker")
    )
    await jobs.submit(
        MediaUploadSubmission(
            draft_id=DRAFT_ID,
            kind=MediaKind.IMAGE,
            source=b"raw-image",
            source_content_type="image/jpeg",
            upload_id=UPLOAD_ID,
        ),
        authorization=AUTHORIZATION,
    )
    processor = BlockingProcessor(MediaKind.IMAGE)
    runner = make_runner(jobs, artifacts, processor, tmp_path, heartbeat_interval_seconds=0.01)

    with fail_after(1):
        async with create_task_group() as tasks:
            tasks.start_soon(runner(actor=TEST_WORKER.effective).process_batch)
            await processor.started.wait()
            await sleep(0.035)
            assert repository.heartbeat_calls >= 2
            processor.resume.set()

    snapshot = await jobs.get(UPLOAD_ID)
    assert snapshot is not None
    assert snapshot.status is MediaJobStatus.COMPLETED


async def test_runner_cleans_outputs_rejected_by_the_claim_fence(tmp_path: Path) -> None:
    artifacts = MemoryArtifacts()
    repository = DiscardingCompletionMediaJobs()
    jobs = MediaProcessingJobService(
        artifacts, uow_factory=partial(MediaScope, repository), actor=WorkerActor(worker_name="test-worker")
    )
    await jobs.submit(
        MediaUploadSubmission(
            draft_id=DRAFT_ID,
            kind=MediaKind.IMAGE,
            source=b"raw-image",
            source_content_type="image/jpeg",
            upload_id=UPLOAD_ID,
        ),
        authorization=AUTHORIZATION,
    )
    runner = make_runner(jobs, artifacts, WritingProcessor(MediaKind.IMAGE), tmp_path)

    await runner(actor=WorkerActor(worker_name="test-worker")).process_batch()
    cleanup = MediaStorageCleanup(jobs, artifacts, actor=WorkerActor(worker_name="test-worker"))
    await cleanup.cleanup_terminal_sources()
    await cleanup.cleanup_terminal_artifacts()

    snapshot = await jobs.get(UPLOAD_ID)
    assert snapshot is not None
    assert snapshot.status is MediaJobStatus.DISCARDED
    assert snapshot.artifacts == ()
    assert artifacts.objects == {}
    assert repository.artifact_objects
    assert all(repository.artifact_objects.values())


async def test_terminal_validation_failure_cleans_raw_while_retryable_failure_keeps_it(tmp_path: Path) -> None:
    for failure, expected_status, raw_exists in (
        (InvalidMediaError(MediaFailureReason.PROBE_INVALID), MediaJobStatus.DEAD, False),
        (RuntimeError("transient"), MediaJobStatus.PENDING, True),
    ):
        artifacts = MemoryArtifacts()
        repository = MemoryMediaJobs()
        jobs = MediaProcessingJobService(
            artifacts,
            max_attempts=2,
            uow_factory=partial(MediaScope, repository),
            actor=WorkerActor(worker_name="test-worker"),
        )
        upload_id = uuid4()
        await jobs.submit(
            MediaUploadSubmission(
                draft_id=DRAFT_ID,
                kind=MediaKind.IMAGE,
                source=b"raw-image",
                source_content_type="image/jpeg",
                upload_id=upload_id,
            ),
            authorization=AUTHORIZATION,
        )
        processor = WritingProcessor(MediaKind.IMAGE, failure=failure)
        runner = make_runner(jobs, artifacts, processor, tmp_path)

        await runner(actor=WorkerActor(worker_name="test-worker")).process_batch()
        cleanup = MediaStorageCleanup(jobs, artifacts, actor=WorkerActor(worker_name="test-worker"))
        await cleanup.cleanup_terminal_sources()

        snapshot = await jobs.get(upload_id)
        assert snapshot is not None
        assert snapshot.status is expected_status
        assert snapshot.attempts == 1
        assert (snapshot.upload.source_object_key in artifacts.objects) is raw_exists
        assert not any(tmp_path.iterdir())


class MediaScope(PublishingFakeUnitOfWork[MemoryMediaJobs]):
    """Share nested job state across shallow copies; this fake does not test rollback isolation."""

    def __init__(self, repository: MemoryMediaJobs) -> None:
        super().__init__(repository, clone=copy)

    @property
    def media_jobs(self) -> MemoryMediaJobs:
        return self.state
