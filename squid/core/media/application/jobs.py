"""Retain uploaded images and videos until workers produce normalized files.

MediaProcessingJobService stores the original upload and queues a job.
MediaProcessingJobRunner retrieves those bytes, normalizes them in a private
temporary directory, and stores the output plus a processing report. Videos also
produce a JPEG thumbnail, called a poster by the processor.

Uploads are identified by UUID; normalized objects are keyed by their content
hash and can be shared. Originals waiting for review are processed where they are
stored, once for all the builds that may show them. MediaStorageCleanup deletes
the other uploads after their jobs finish and removes normalized objects when no retained reference needs them.
"""

import asyncio
import hashlib
import hmac
import json
import logging
import os
import stat
import tempfile
from collections.abc import Callable, Collection, Sequence
from dataclasses import asdict, dataclass
from datetime import timedelta
from functools import partial
from pathlib import Path, PurePosixPath
from typing import Annotated, Literal, Protocol
from uuid import UUID, uuid4

import anyio.to_thread
from pydantic import BaseModel, ConfigDict, Field
from whenever import Instant

from squid.core.actors import ActingContext, Actor
from squid.core.artifacts import ArtifactStore
from squid.core.concurrency import run_all_settled, task_group
from squid.core.errors import InvalidStateError, SquidError, ValidationError
from squid.core.i18n import tr
from squid.core.media.application.commands import MediaProcessingRequest
from squid.core.media.application.services import MediaProcessingService
from squid.core.media.domain import (
    MediaArtifact,
    MediaKind,
    MediaLimits,
    MediaProcessingAction,
    MediaProcessingReport,
)
from squid.core.media.domain.jobs import MediaArtifactRole, MediaJobStatus, OriginalState
from squid.core.media.errors import (
    InvalidMediaError,
    MediaArtifactCleanupInProgressError,
    MediaDraftNotFoundError,
    MediaDraftRevisionConflictError,
    MediaDraftStateConflictError,
    MediaJobArtifactError,
    MediaJobClaimLostError,
    MediaJobSourceError,
    MediaLimitExceededError,
    MediaProcessingError,
    MediaUploadConflictError,
)
from squid.core.unit_of_work import UnitOfWork, UnitOfWorkFactory
from squid.core.worker_context import worker_execution
from squid_i18n import md_tr

logger = logging.getLogger(__name__)

MAX_MEDIA_JOB_CLAIM = 32
MAX_MEDIA_JOB_CLEANUP = 500
DEFAULT_MEDIA_JOB_ATTEMPTS = 3
MEDIA_JOB_HEARTBEAT_INTERVAL_SECONDS = 30.0
MEDIA_ARTIFACT_PUBLICATION_LEASE = timedelta(hours=48)
"""Crash-recovery lease covering the object-store publish phase after processing.

Object storage allows at most ten retries with 60-second connect and one-hour read
timeouts. A video publishes at most three sequential objects; conservatively counting
an initial attempt plus all ten retries for every object takes under thirty-four hours
before SDK backoff, leaving more than fourteen hours of lease margin. Active workers
also renew their claim before and after every publication.
"""
MEDIA_ARTIFACT_CLEANUP_CLAIM = timedelta(hours=24)
"""Recovery window for an object deletion that may still be running after worker loss."""


@dataclass(frozen=True, slots=True)
class MediaDraftUploadAuthorization:
    """Owner and revision proof that persistence must revalidate atomically."""

    owner_account_id: int
    draft_revision: int

    def __post_init__(self) -> None:
        if self.owner_account_id < 1 or self.draft_revision < 0:
            msg = tr(t"media-media-draft-upload = Media draft upload authorization is invalid.")
            raise ValidationError(msg)


@dataclass(frozen=True, slots=True)
class MediaUploadSubmission:
    """Raw upload bytes, declared content type, and an optional UUID for retries."""

    draft_id: UUID
    kind: MediaKind
    source: bytes
    source_content_type: str

    upload_id: UUID | None = None

    def __post_init__(self) -> None:
        if self.draft_id.int == 0 or (self.upload_id is not None and self.upload_id.int == 0):
            msg = tr(t"media-media-upload-draft = Media upload and draft identifiers cannot be nil UUIDs.")
            raise ValidationError(msg)
        if not self.source:
            msg = tr(t"media-media-uploads-empty = Media uploads cannot be empty.")
            raise ValidationError(msg)
        _require_content_type(self.source_content_type)


@dataclass(frozen=True, slots=True)
class StagedMediaUploadSubmission:
    """A transport-staged file that the caller must keep private and unchanged until submission ends."""

    draft_id: UUID
    kind: MediaKind
    source_path: Path
    source_content_type: str

    upload_id: UUID | None = None

    def __post_init__(self) -> None:
        if self.draft_id.int == 0 or (self.upload_id is not None and self.upload_id.int == 0):
            msg = tr(t"media-media-upload-draft = Media upload and draft identifiers cannot be nil UUIDs.")
            raise ValidationError(msg)
        _require_content_type(self.source_content_type)


@dataclass(frozen=True, slots=True)
class MediaUploadMetadata:
    """Immutable metadata for a raw upload in object storage."""

    id: UUID
    draft_id: UUID | None
    """None for an original shared by every build that may show it."""
    kind: MediaKind
    source_content_type: str
    source_byte_size: int
    source_sha256: str
    source_object_key: str

    created_at: Instant | None = None
    raw_deleted_at: Instant | None = None

    def __post_init__(self) -> None:
        if self.id.int == 0 or (self.draft_id is not None and self.draft_id.int == 0):
            msg = tr(t"media-media-upload-identifiers = Media upload identifiers cannot be nil UUIDs.")
            raise ValidationError(msg)
        if self.source_byte_size <= 0:
            msg = tr(t"media-media-source-byte = Media source byte size must be positive.")
            raise ValidationError(msg)
        _require_content_type(self.source_content_type)
        _require_sha256(self.source_sha256)
        _require_object_key(self.source_object_key)


@dataclass(frozen=True, slots=True)
class StoredMediaArtifact:
    """Durable metadata for content-addressed normalized content."""

    role: MediaArtifactRole
    object_key: str
    content_type: str
    byte_size: int
    sha256: str
    width: int | None
    height: int | None

    def __post_init__(self) -> None:
        _require_object_key(self.object_key)
        _require_sha256(self.sha256)
        _require_content_type(self.content_type)
        if self.byte_size <= 0:
            msg = tr(t"media-media-artifact-byte = Media artifact byte size must be positive.")
            raise ValidationError(msg)
        if (self.width is None) != (self.height is None):
            msg = tr(
                t"media-artifact-dimensions-either = Media artifact "
                t"dimensions must either both be present or both be absent."
            )
            raise ValidationError(msg)
        if self.width is not None and (self.width <= 0 or self.height is None or self.height <= 0):
            msg = tr(t"media-media-artifact-dimensions = Media artifact dimensions must be positive.")
            raise ValidationError(msg)
        if self.role is MediaArtifactRole.REPORT and self.width is not None:
            msg = tr(t"media-reports-not-pixel = Normalization reports do not have pixel dimensions.")
            raise ValidationError(msg)
        if self.role is not MediaArtifactRole.REPORT and self.width is None:
            msg = tr(t"media-visual-media-artifacts = Visual media artifacts require pixel dimensions.")
            raise ValidationError(msg)


@dataclass(frozen=True, slots=True)
class ClaimedMediaJob:
    """A processing request owned by one worker claim.

    attempts counts recorded failures before this claim, not the number of claims.
    Every state change must match claim_token so a reclaimed job rejects old results.
    """

    upload: MediaUploadMetadata
    attempts: int
    claimed_at: Instant
    claim_token: UUID

    def __post_init__(self) -> None:
        if self.attempts < 0 or self.claim_token.int == 0:
            msg = tr(t"media-claimed-media-job = Claimed media job metadata is invalid.")
            raise ValidationError(msg)


@dataclass(frozen=True, slots=True)
class MediaJobSnapshot:
    """Job state and stored outputs for one upload.

    A draft listing reports that draft's view: it may show DISCARDED even when
    another draft retains the shared job, and upload.draft_id identifies the listed draft.
    """

    upload: MediaUploadMetadata
    status: MediaJobStatus
    attempts: int
    available_at: Instant
    claimed_at: Instant | None
    claim_token: UUID | None
    completed_at: Instant | None
    dead_at: Instant | None
    discarded_at: Instant | None
    last_error: str | None
    artifacts: tuple[StoredMediaArtifact, ...] = ()


@dataclass(frozen=True, slots=True)
class MediaJobFailureOutcome:
    """Result of a claim-fenced failure transition."""

    applied: bool
    dead: bool


@dataclass(frozen=True, slots=True)
class MediaArtifactCleanupOutcome:
    """Counts from one durable normalized-artifact cleanup pass."""

    attempted: int
    deleted: int
    failed: int
    publishers_active: bool = False


@dataclass(frozen=True, slots=True)
class MediaEnqueueOutcome:
    """Whether registration created a job and the durable state now in effect."""

    created: bool
    status: MediaJobStatus


@dataclass(frozen=True, slots=True)
class TerminalMediaSource:
    """A raw object still awaiting deletion after a terminal job transition."""

    upload_id: UUID
    object_key: str


@dataclass(frozen=True, slots=True)
class ArtifactCleanupClaim:
    """Authority to delete one unreferenced media object."""

    object_key: str
    claim_token: UUID


class MediaJobRepository(Protocol):
    """Durable metadata and claim-fenced queue operations."""

    async def stage_source(self, upload: MediaUploadMetadata) -> None: ...

    async def finish_source_staging(self, object_key: str) -> None: ...

    async def enqueue(
        self,
        upload: MediaUploadMetadata,
        limits: MediaLimits,
        *,
        authorization: MediaDraftUploadAuthorization,
    ) -> MediaEnqueueOutcome: ...

    async def get(self, upload_id: UUID) -> MediaJobSnapshot | None: ...

    async def list_for_draft(self, draft_id: UUID) -> Sequence[MediaJobSnapshot]: ...

    async def discard(self, draft_id: UUID, upload_id: UUID) -> bool: ...

    async def attach(self, source_id: UUID, target_id: UUID, upload_id: UUID, limits: MediaLimits) -> bool: ...

    async def queue_originals(self, limits: MediaLimits) -> int: ...

    async def original_states(
        self, attachment_ids: Collection[str], limits: MediaLimits
    ) -> dict[str, OriginalState]: ...

    async def attach_original(
        self, draft_id: UUID, attachment_id: str, limits: MediaLimits, *, editing: bool
    ) -> UUID: ...

    async def claim(self, *, limit: int) -> Sequence[ClaimedMediaJob]: ...

    async def heartbeat(self, job: ClaimedMediaJob) -> bool: ...

    async def defer(self, job: ClaimedMediaJob, *, until: Instant) -> bool: ...

    async def complete(
        self,
        job: ClaimedMediaJob,
        artifacts: Sequence[StoredMediaArtifact],
        limits: MediaLimits,
    ) -> bool: ...

    async def fail(
        self,
        job: ClaimedMediaJob,
        error: str,
        *,
        max_attempts: int,
        terminal: bool,
    ) -> MediaJobFailureOutcome: ...

    async def terminal_sources(self, *, limit: int) -> Sequence[TerminalMediaSource]: ...

    async def mark_source_deleted(self, source: TerminalMediaSource) -> bool: ...

    async def track_artifacts(
        self,
        job: ClaimedMediaJob,
        artifacts: Sequence[StoredMediaArtifact],
    ) -> bool: ...

    async def release_artifacts(
        self,
        job: ClaimedMediaJob,
        artifacts: Sequence[StoredMediaArtifact],
    ) -> None: ...

    async def claim_artifact_cleanup(self, *, limit: int) -> tuple[ArtifactCleanupClaim, ...]: ...

    async def resolve_artifact_cleanup(
        self, resolutions: Sequence[tuple[ArtifactCleanupClaim, str | None]]
    ) -> None: ...


class MediaProcessingJobService:
    """Stage raw uploads and commit each queue transition in its own unit of work.

    Object writes happen before registration. Reusing an upload UUID is idempotent
    only when its metadata matches. Workers receive committed claims and must check
    their tokens before publishing objects or recording results.
    """

    def __init__(
        self,
        artifacts: ArtifactStore,
        *,
        uow_factory: UnitOfWorkFactory[MediaUnitOfWork],
        limits: MediaLimits | None = None,
        max_attempts: int = DEFAULT_MEDIA_JOB_ATTEMPTS,
        actor: Actor,
    ) -> None:
        self._actor = actor
        if max_attempts < 1:
            msg = tr(t"media-media-attempts-positive = Media processing attempts must be positive.")
            raise InvalidStateError(msg)
        self._uow_factory = uow_factory
        self._artifacts = artifacts
        self._limits = limits or MediaLimits()
        self._max_attempts = max_attempts

    @property
    def limits(self) -> MediaLimits:
        """Return the same source and output limits enforced by the worker."""
        return self._limits

    async def submit(self, submission: MediaUploadSubmission, *, authorization: MediaDraftUploadAuthorization) -> UUID:
        """Stage a raw object and idempotently enqueue its immutable metadata."""
        return await self._submit(submission, authorization=authorization)

    async def submit_staged(
        self, submission: StagedMediaUploadSubmission, *, authorization: MediaDraftUploadAuthorization
    ) -> UUID:
        """Stage a bounded regular file without buffering it in application memory."""
        return await self._submit(submission, authorization=authorization)

    async def _submit(
        self,
        submission: MediaUploadSubmission | StagedMediaUploadSubmission,
        *,
        authorization: MediaDraftUploadAuthorization,
    ) -> UUID:
        limit = self._limits.max_file_bytes(submission.kind)
        if isinstance(submission, StagedMediaUploadSubmission):
            byte_size, digest = await anyio.to_thread.run_sync(
                _staged_source_metadata,
                submission.source_path,
                limit,
                abandon_on_cancel=False,
            )
        else:
            byte_size = len(submission.source)
            if byte_size > limit:
                raise ValidationError(
                    md_tr(
                        t"media-media-upload-exceeds = Media upload exceeds the {limit}-byte source limit.",
                    )
                )
            digest = hashlib.sha256(submission.source).hexdigest()
        upload_id = submission.upload_id or uuid4()
        # Every attempt owns its bytes until registration transfers them to a new job.
        object_key = f"media/raw/{upload_id}/{uuid4()}"
        content_type = submission.source_content_type
        upload = MediaUploadMetadata(
            id=upload_id,
            draft_id=submission.draft_id,
            kind=submission.kind,
            source_content_type=content_type,
            source_byte_size=byte_size,
            source_sha256=digest,
            source_object_key=object_key,
        )
        async with self._uow_factory() as uow:
            await uow.media_jobs.stage_source(upload)
            await uow.commit()
        if isinstance(submission, StagedMediaUploadSubmission):
            stored = await self._artifacts.put_path(
                object_key, submission.source_path, content_type=content_type, max_bytes=limit
            )
        else:
            stored = await self._artifacts.put(object_key, submission.source, content_type=content_type)
        if stored.byte_size != byte_size or stored.sha256 not in {None, digest}:
            await self._artifacts.delete(object_key)
            msg = "Object storage did not confirm the staged media upload."
            raise MediaJobArtifactError(msg)
        try:
            async with self._uow_factory() as uow:
                outcome = await uow.media_jobs.enqueue(upload, self._limits, authorization=authorization)
                if outcome.created:
                    await uow.media_jobs.finish_source_staging(object_key)
                    await uow.commit()
                    return upload_id
        except (
            MediaJobArtifactError,
            MediaLimitExceededError,
            MediaDraftNotFoundError,
            MediaDraftRevisionConflictError,
            MediaDraftStateConflictError,
            MediaUploadConflictError,
        ):
            await self._artifacts.delete(object_key)
            raise
        # The existing job owns a different raw object. Its state and bytes survive this replay.
        await self._artifacts.delete(object_key)
        return upload_id

    async def get(self, upload_id: UUID) -> MediaJobSnapshot | None:
        async with self._uow_factory() as uow:
            return await uow.media_jobs.get(upload_id)

    async def list_for_draft(self, draft_id: UUID) -> Sequence[MediaJobSnapshot]:
        """List retained upload state for one draft in creation order."""
        async with self._uow_factory() as uow:
            return await uow.media_jobs.list_for_draft(draft_id)

    async def download(self, artifact: StoredMediaArtifact, destination: Path) -> bool:
        """Copy a normalized artifact to disk and return whether its size and digest match."""
        copied = await self._artifacts.get_path(artifact.object_key, destination, max_bytes=artifact.byte_size)
        return copied is not None and copied.byte_size == artifact.byte_size and copied.sha256 == artifact.sha256

    async def discard(self, draft_id: UUID, upload_id: UUID) -> bool:
        """Discard a draft's upload reference, retaining the shared job if another draft needs it."""
        async with self._uow_factory() as uow:
            result = await uow.media_jobs.discard(draft_id, upload_id)
            await uow.commit()
            return result

    async def attach(self, source_id: UUID, target_id: UUID, upload_id: UUID) -> bool:
        """Attach an upload to another draft of the same owner, enforcing its capacity limits."""
        async with self._uow_factory() as uow:
            result = await uow.media_jobs.attach(source_id, target_id, upload_id, self._limits)
            await uow.commit()
            return result

    async def queue_originals(self) -> int:
        """Queue the originals waiting for review that are not queued yet, and return how many."""
        self._actor.require_worker()
        async with self._uow_factory() as uow:
            queued = await uow.media_jobs.queue_originals(self._limits)
            await uow.commit()
            return queued

    async def original_states(self, attachment_ids: Collection[str]) -> dict[str, OriginalState]:
        async with self._uow_factory() as uow:
            return await uow.media_jobs.original_states(attachment_ids, self._limits)

    async def attach_original(self, draft_id: UUID, attachment_id: str) -> UUID:
        """Add a processed original to an open draft and return its upload. Repeating this changes nothing."""
        async with self._uow_factory() as uow:
            upload = await uow.media_jobs.attach_original(draft_id, attachment_id, self._limits, editing=True)
            await uow.commit()
            return upload

    async def claim(self, *, limit: int = 8) -> Sequence[ClaimedMediaJob]:
        """Commit claims for ready or abandoned work before returning it to workers."""
        self._actor.require_worker()
        async with self._uow_factory() as uow:
            if not 1 <= limit <= MAX_MEDIA_JOB_CLAIM:
                maximum = MAX_MEDIA_JOB_CLAIM
                raise InvalidStateError(
                    md_tr(
                        t"media-media-job-claim = Media job claim limit must be between 1 and {maximum}.",
                    )
                )
            result = await uow.media_jobs.claim(limit=limit)
            await uow.commit()
            return result

    async def heartbeat(self, job: ClaimedMediaJob) -> bool:
        """Renew a current media claim and every publication lease it owns."""
        self._actor.require_worker()
        async with self._uow_factory() as uow:
            result = await uow.media_jobs.heartbeat(job)
            await uow.commit()
            return result

    async def defer(self, job: ClaimedMediaJob, *, until: Instant) -> bool:
        """Release a current claim without consuming a processing attempt."""
        self._actor.require_worker()
        async with self._uow_factory() as uow:
            result = await uow.media_jobs.defer(job, until=until)
            await uow.commit()
            return result

    async def complete(self, job: ClaimedMediaJob, artifacts: Sequence[StoredMediaArtifact]) -> bool:
        """Record published artifacts, returning False if the job claim is no longer current."""
        self._actor.require_worker()
        async with self._uow_factory() as uow:
            result = await uow.media_jobs.complete(job, artifacts, self._limits)
            await uow.commit()
            return result

    async def fail(self, job: ClaimedMediaJob, error: Exception, *, terminal: bool) -> MediaJobFailureOutcome:
        self._actor.require_worker()
        async with self._uow_factory() as uow:
            message = str(error) if isinstance(error, SquidError | MediaJobSourceError) else type(error).__name__
            result = await uow.media_jobs.fail(
                job,
                message,
                max_attempts=self._max_attempts,
                terminal=terminal,
            )
            await uow.commit()
            return result

    async def terminal_sources(self, *, limit: int = 100) -> Sequence[TerminalMediaSource]:
        self._actor.require_worker()
        async with self._uow_factory() as uow:
            if not 1 <= limit <= MAX_MEDIA_JOB_CLEANUP:
                maximum = MAX_MEDIA_JOB_CLEANUP
                raise InvalidStateError(
                    md_tr(
                        t"media-media-source-cleanup = Media source cleanup limit must be between 1 and {maximum}.",
                    )
                )
            # Listing first discards jobs no draft or build references any more.
            sources = await uow.media_jobs.terminal_sources(limit=limit)
            await uow.commit()
            return sources

    async def mark_source_deleted(self, source: TerminalMediaSource) -> bool:
        self._actor.require_worker()
        async with self._uow_factory() as uow:
            result = await uow.media_jobs.mark_source_deleted(source)
            await uow.commit()
            return result

    async def track_artifacts(self, job: ClaimedMediaJob, artifacts: Sequence[StoredMediaArtifact]) -> bool:
        """Register possible object keys before publishing bytes to storage."""
        self._actor.require_worker()
        async with self._uow_factory() as uow:
            result = await uow.media_jobs.track_artifacts(job, artifacts)
            await uow.commit()
            return result

    async def release_artifacts(self, job: ClaimedMediaJob, artifacts: Sequence[StoredMediaArtifact]) -> None:
        """Release only this claim's per-object publication leases."""
        self._actor.require_worker()
        async with self._uow_factory() as uow:
            await uow.media_jobs.release_artifacts(job, artifacts)
            await uow.commit()

    async def cleanup_artifacts(self, *, limit: int = 100) -> MediaArtifactCleanupOutcome:
        """Claim unreferenced objects for deletion, then record each storage result."""
        self._actor.require_worker()
        if not 1 <= limit <= MAX_MEDIA_JOB_CLEANUP:
            maximum = MAX_MEDIA_JOB_CLEANUP
            raise InvalidStateError(
                md_tr(
                    t"media-media-artifact-cleanup = Media artifact cleanup limit must be between 1 and {maximum}.",
                )
            )
        async with self._uow_factory() as uow:
            claims = await uow.media_jobs.claim_artifact_cleanup(limit=limit)
            await uow.commit()
        resolutions: list[tuple[ArtifactCleanupClaim, str | None]] = []
        deleted = 0
        for claim in claims:
            try:
                await self._artifacts.delete(claim.object_key)
            except Exception as error:
                resolutions.append((claim, type(error).__name__[:4000]))
            else:
                deleted += 1
                resolutions.append((claim, None))
        if resolutions:
            async with self._uow_factory() as uow:
                await uow.media_jobs.resolve_artifact_cleanup(resolutions)
                await uow.commit()
        return MediaArtifactCleanupOutcome(len(claims), deleted, len(claims) - deleted)


class MediaStorageCleanup:
    """Run raw and normalized object cleanup independently of the processing worker."""

    def __init__(self, jobs: MediaProcessingJobService, artifacts: ArtifactStore, *, actor: Actor) -> None:
        self._actor = actor
        self._jobs = jobs
        self._artifacts = artifacts

    async def process_batch(self, *, limit: int = 100) -> None:
        """Retry deletion of finished jobs' source files and unreferenced normalized objects."""
        self._actor.require_worker()
        await self.cleanup_terminal_sources(limit=limit)
        await self.cleanup_terminal_artifacts(limit=limit)

    async def cleanup_terminal_sources(self, *, limit: int = 100) -> None:
        """Retry idempotent deletion of raw objects committed to terminal states."""
        self._actor.require_worker()
        for source in await self._jobs.terminal_sources(limit=limit):
            try:
                await self._artifacts.delete(source.object_key)
                await self._jobs.mark_source_deleted(source)
            except Exception:
                logger.exception(
                    "Media raw-object cleanup failed",
                    extra={"squid.media.upload_id": str(source.upload_id)},
                )

    async def cleanup_terminal_artifacts(self, *, limit: int = 100) -> None:
        """Retry reference-fenced deletion of normalized objects and reports."""
        self._actor.require_worker()
        outcome = await self._jobs.cleanup_artifacts(limit=limit)
        if outcome.failed:
            logger.warning(
                "Media normalized-artifact cleanup completed with failures",
                extra={
                    "squid.media.cleanup.attempted": outcome.attempted,
                    "squid.media.cleanup.deleted": outcome.deleted,
                    "squid.media.cleanup.failed": outcome.failed,
                },
            )


class MediaProcessingJobRunner:
    """Normalize claimed uploads in private directories and publish verified outputs.

    Each job is its own invocation, run by the runner `attempts` opens; without
    `attempts`, jobs run as this runner.
    """

    def __init__(
        self,
        jobs: MediaProcessingJobService,
        artifacts: ArtifactStore,
        processing: MediaProcessingService,
        *,
        working_directory: Path | None = None,
        heartbeat_interval_seconds: float = MEDIA_JOB_HEARTBEAT_INTERVAL_SECONDS,
        attempts: Callable[[ActingContext], MediaProcessingJobRunner] | None = None,
        actor: Actor,
    ) -> None:
        self._actor = actor
        self._attempts = attempts or (lambda _attempt: self)
        if jobs.limits != processing.limits:
            msg = tr(t"media-media-queue-processor = Media queue and processor limits must match.")
            raise InvalidStateError(msg)
        if heartbeat_interval_seconds <= 0:
            msg = tr(t"media-media-job-heartbeat = Media job heartbeat interval must be positive.")
            raise InvalidStateError(msg)
        self._jobs = jobs
        self._artifacts = artifacts
        self._processing = processing
        self._working_directory = working_directory
        self._heartbeat_interval_seconds = heartbeat_interval_seconds

    async def queue_originals(self) -> None:
        """Process the originals waiting for review before anyone has to choose their builds."""
        await self._jobs.queue_originals()

    async def process_batch(self, *, limit: int = 8) -> None:
        """Claim and process a bounded batch without coupling work to storage cleanup."""
        self._actor.require_worker()
        claimed = await self._jobs.claim(limit=limit)
        # Let independent jobs finish if one fails. Cancelling siblings would skip
        # their failure transitions and leave their database claims until expiry.
        # Unexpected failures are raised after every job has settled.
        await run_all_settled([partial(self._process, job) for job in claimed])

    async def _process(self, job: ClaimedMediaJob) -> None:
        with worker_execution("media-processing", job.claim_token) as attempt:
            runner = self._attempts(attempt)
            claim_lost = asyncio.Event()
            async with task_group() as heartbeat:
                heartbeat.start_soon(runner._maintain_claim, job, claim_lost, name=f"media-heartbeat-{job.upload.id}")
                try:
                    await runner._process_claim(job, claim_lost)
                finally:
                    # Stop renewal on every exit path, including cancellation and lost claims.
                    heartbeat.cancel_scope.cancel()

    async def _process_claim(self, job: ClaimedMediaJob, claim_lost: asyncio.Event) -> None:
        with tempfile.TemporaryDirectory(prefix="squid-media-", dir=self._working_directory) as temporary_name:
            temporary = Path(temporary_name)
            temporary.chmod(0o700)
            source_path = temporary / "source"
            try:
                await self._load_source(job, source_path)
                artifacts = await self._process_and_store(job, source_path, temporary, claim_lost)
                try:
                    completed = await self._jobs.complete(job, artifacts)
                finally:
                    await self._jobs.release_artifacts(job, artifacts)
                if not completed:
                    return
            except MediaArtifactCleanupInProgressError as error:
                await self._jobs.defer(job, until=error.retry_at)
            except MediaJobClaimLostError:
                return
            except Exception as error:
                if isinstance(error, MediaProcessingError):
                    logger.warning(
                        "Media processing failed for upload %s: operation=%s reason=%s exit_code=%s",
                        job.upload.id,
                        error.operation,
                        error.reason.value,
                        error.exit_code,
                        exc_info=True,
                    )
                else:
                    logger.exception("Media processing failed unexpectedly for upload %s", job.upload.id)
                await self._jobs.fail(job, error, terminal=_is_terminal(error))

    async def _maintain_claim(self, job: ClaimedMediaJob, claim_lost: asyncio.Event) -> None:
        """Renew the claim during processing and block publication once it is lost."""
        while True:
            await asyncio.sleep(self._heartbeat_interval_seconds)
            try:
                current = await self._jobs.heartbeat(job)
            except Exception:
                # The lease outlasts several missed renewals, and publication checks the claim itself.
                logger.warning(
                    "Media job heartbeat failed; retrying",
                    extra={"squid.media.upload_id": str(job.upload.id)},
                    exc_info=True,
                )
                continue
            if not current:
                claim_lost.set()
                return

    async def _require_claim(self, job: ClaimedMediaJob, claim_lost: asyncio.Event) -> None:
        if claim_lost.is_set() or not await self._jobs.heartbeat(job):
            claim_lost.set()
            raise MediaJobClaimLostError

    async def _load_source(self, job: ClaimedMediaJob, destination: Path) -> None:
        try:
            source = await self._artifacts.get_path(
                job.upload.source_object_key,
                destination,
                max_bytes=self._jobs.limits.max_source_bytes,
            )
        except ValueError as error:
            msg = "The queued raw media object exceeds its source limit."
            raise MediaJobSourceError(msg) from error
        if source is None:
            msg = "The queued raw media object is missing."
            raise MediaJobSourceError(msg)
        if (
            source.byte_size != job.upload.source_byte_size
            or source.sha256 is None
            or not hmac.compare_digest(
                source.sha256,
                job.upload.source_sha256,
            )
        ):
            msg = "The queued raw media object no longer matches its immutable metadata."
            raise MediaJobSourceError(msg)

    async def _process_and_store(
        self,
        job: ClaimedMediaJob,
        source_path: Path,
        temporary: Path,
        claim_lost: asyncio.Event,
    ) -> tuple[StoredMediaArtifact, ...]:
        output_path = temporary / "original"
        poster_path = temporary / "poster.jpg" if job.upload.kind is MediaKind.VIDEO else None
        result = await self._processing.process(
            MediaProcessingRequest(
                kind=job.upload.kind,
                source_path=source_path,
                output_path=output_path,
                poster_path=poster_path,
            )
        )
        await self._require_claim(job, claim_lost)
        files = [(MediaArtifactRole.OUTPUT, result.output_path, result.report.output)]
        if result.report.poster is not None:
            if result.poster_path is None:
                msg = "A video processing result omitted its poster path."
                raise MediaJobArtifactError(msg)
            files.append((MediaArtifactRole.VIDEO_THUMBNAIL, result.poster_path, result.report.poster))
        prepared: list[tuple[StoredMediaArtifact, bytes]] = []
        for role, path, facts in files:
            data = await asyncio.to_thread(_read_verified, path, facts, self._jobs.limits.max_output_bytes)
            prepared.append(
                (
                    self._artifact_metadata(
                        role, data, facts.content_type, facts.sha256, width=facts.width, height=facts.height
                    ),
                    data,
                )
            )
        report = _encode_report(result.report)
        report_digest = hashlib.sha256(report).hexdigest()
        prepared.append(
            (
                self._artifact_metadata(
                    MediaArtifactRole.REPORT,
                    report,
                    "application/json",
                    report_digest,
                    width=None,
                    height=None,
                ),
                report,
            )
        )
        # Commit leases before writing bytes so cleanup cannot race these publications.
        artifacts = tuple(artifact for artifact, _ in prepared)
        if not await self._jobs.track_artifacts(job, artifacts):
            raise MediaJobClaimLostError
        try:
            # Each post-write heartbeat also fences the next write, with no intervening await.
            await self._require_claim(job, claim_lost)
            for artifact, data in prepared:
                await self._store_artifact(artifact, data)
                try:
                    await self._require_claim(job, claim_lost)
                except MediaJobClaimLostError:
                    # The write may have finished after cleanup deleted the same key.
                    # Track it again so cleanup sees the newly written object.
                    await self._jobs.track_artifacts(job, artifacts)
                    raise
        except Exception:
            await self._jobs.release_artifacts(job, artifacts)
            raise
        return artifacts

    @staticmethod
    def _artifact_metadata(
        role: MediaArtifactRole,
        data: bytes,
        content_type: str,
        digest: str,
        *,
        width: int | None,
        height: int | None,
    ) -> StoredMediaArtifact:
        namespace = {
            MediaArtifactRole.OUTPUT: "normalized",
            MediaArtifactRole.VIDEO_THUMBNAIL: "posters",
            MediaArtifactRole.REPORT: "reports",
        }[role]
        object_key = f"media/{namespace}/{digest[:2]}/{digest}"
        return StoredMediaArtifact(
            role=role,
            object_key=object_key,
            content_type=content_type,
            byte_size=len(data),
            sha256=digest,
            width=width,
            height=height,
        )

    async def _store_artifact(self, artifact: StoredMediaArtifact, data: bytes) -> None:
        metadata = await self._artifacts.put(artifact.object_key, data, content_type=artifact.content_type)
        if metadata.byte_size != len(data) or metadata.sha256 not in {None, artifact.sha256}:
            msg = "Object storage did not confirm a normalized media artifact."
            raise MediaJobArtifactError(msg)


def _is_terminal(error: Exception) -> bool:
    return isinstance(error, InvalidMediaError | MediaLimitExceededError | MediaProcessingError | MediaJobSourceError)


def _staged_source_metadata(path: Path, max_bytes: int) -> tuple[int, str]:
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    descriptor = os.open(path, flags)
    try:
        initial = os.fstat(descriptor)
        if not stat.S_ISREG(initial.st_mode):
            msg = tr(t"media-media-uploads-staged = Media uploads must be staged as regular files.")
            raise ValidationError(msg)
        if initial.st_size <= 0:
            msg = tr(t"media-media-uploads-empty = Media uploads cannot be empty.")
            raise ValidationError(msg)
        if initial.st_size > max_bytes:
            limit = max_bytes
            raise ValidationError(
                md_tr(
                    t"media-media-upload-exceeds = Media upload exceeds the {limit}-byte source limit.",
                )
            )
        digest = hashlib.sha256()
        with os.fdopen(descriptor, "rb") as stream:
            descriptor = -1
            while chunk := stream.read(1024 * 1024):
                digest.update(chunk)
            current = os.fstat(stream.fileno())
        if (
            current.st_dev,
            current.st_ino,
            current.st_size,
            current.st_mtime_ns,
        ) != (
            initial.st_dev,
            initial.st_ino,
            initial.st_size,
            initial.st_mtime_ns,
        ):
            msg = tr(t"media-media-upload-changed = Media upload changed while it was being staged.")
            raise ValidationError(msg)
        return initial.st_size, digest.hexdigest()
    finally:
        if descriptor >= 0:
            os.close(descriptor)


def _read_verified(path: Path, expected: MediaArtifact, limit: int) -> bytes:
    if expected.byte_size > limit:
        msg = "A normalized media artifact exceeds its output limit."
        raise MediaJobArtifactError(msg)
    try:
        with path.open("rb") as stream:
            data = stream.read(expected.byte_size + 1)
    except OSError as error:
        msg = "A normalized media artifact cannot be read."
        raise MediaJobArtifactError(msg) from error
    digest = hashlib.sha256(data).hexdigest()
    if len(data) != expected.byte_size or not hmac.compare_digest(digest, expected.sha256):
        msg = "A normalized media artifact does not match its report."
        raise MediaJobArtifactError(msg)
    return data


type _NonnegativeInt = Annotated[int, Field(strict=True, ge=0)]
type _PositiveInt = Annotated[int, Field(strict=True, ge=1)]


class _MediaReportJson(BaseModel):
    """Versioned JSON stored alongside normalized media artifacts."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    class Probe(BaseModel):
        model_config = ConfigDict(extra="forbid", frozen=True)

        container_names: tuple[str, ...]
        video_codec: str
        width: _PositiveInt
        height: _PositiveInt
        frame_rate_numerator: _NonnegativeInt
        frame_rate_denominator: _PositiveInt
        duration_milliseconds: _NonnegativeInt | None
        audio_codec: str | None
        frame_count: _NonnegativeInt | None

    class Artifact(BaseModel):
        model_config = ConfigDict(extra="forbid", frozen=True)

        content_type: str
        byte_size: _PositiveInt
        sha256: str
        width: _PositiveInt
        height: _PositiveInt

    schema_version: Literal[1] = 1
    kind: MediaKind
    source_bytes: _NonnegativeInt
    input_probe: Probe
    output_probe: Probe
    output: Artifact
    poster: Artifact | None
    actions: tuple[MediaProcessingAction, ...]


def _encode_report(report: MediaProcessingReport) -> bytes:
    payload = _MediaReportJson.model_validate(asdict(report)).model_dump(mode="json")
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode()


def _require_sha256(value: str) -> None:
    if len(value) != 64 or any(character not in "0123456789abcdef" for character in value):
        msg = tr(t"media-media-sha-lowercase = Media SHA-256 values must be lowercase hexadecimal.")
        raise ValidationError(msg)


def _require_object_key(value: str) -> None:
    normalized = PurePosixPath(value)
    if normalized.is_absolute() or not normalized.parts or any(part in {"", ".", ".."} for part in normalized.parts):
        msg = tr(t"media-media-object-keys = Media object keys must be non-empty relative paths without traversal.")
        raise ValidationError(msg)


def _require_content_type(value: str) -> None:
    if value != value.strip() or not value or len(value) > 255 or any(ord(character) < 32 for character in value):
        msg = tr(
            t"media-media-content-types = Media content "
            t"types must be 1-255 printable characters without surrounding whitespace."
        )
        raise ValidationError(msg)


class MediaUnitOfWork(UnitOfWork, Protocol):
    @property
    def media_jobs(self) -> MediaJobRepository: ...
