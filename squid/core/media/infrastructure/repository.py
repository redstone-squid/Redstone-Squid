"""PostgreSQL metadata and claim-token queue for media processing."""

from collections.abc import Callable, Collection, Sequence
from dataclasses import replace
from typing import Any, cast, override
from uuid import UUID, uuid4

from sqlalchemy import (
    Numeric,
    Text,
    and_,
    bindparam,
    column,
    delete,
    exists,
    func,
    insert,
    or_,
    select,
    table,
    text,
    true,
    type_coerce,
    update,
)
from sqlalchemy.engine import CursorResult
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import with_expression
from whenever import Instant

from squid.core.attachments.models import Attachment
from squid.core.attachments.service import preview_type
from squid.core.builds.domain import BuildStatus
from squid.core.builds.models import Build
from squid.core.errors import ValidationError
from squid.core.media.application.image_mirrors import PREVIEW_VERSION, RetainedPreviewClaim
from squid.core.media.application.jobs import (
    MEDIA_ARTIFACT_PUBLICATION_LEASE,
    ArtifactCleanupClaim,
    ClaimedMediaJob,
    MediaDraftUploadAuthorization,
    MediaEnqueueOutcome,
    MediaJobFailureOutcome,
    MediaJobRepository,
    MediaJobSnapshot,
    MediaUploadConflictError,
    MediaUploadMetadata,
    StoredMediaArtifact,
    TerminalMediaSource,
)
from squid.core.media.domain import MediaBatchTotals, MediaKind, MediaLimits
from squid.core.media.domain.jobs import MediaArtifactRole, MediaJobStatus, OriginalState
from squid.core.media.domain.models import IMAGE_CONTENT_TYPES, VIDEO_CONTENT_TYPES
from squid.core.media.errors import (
    MediaDraftNotFoundError,
    MediaDraftRevisionConflictError,
    MediaDraftStateConflictError,
    MediaJobArtifactError,
    MediaLimitExceededError,
)
from squid.core.media.infrastructure.artifact_publication import PostgresArtifactPublicationRepository
from squid.core.media.infrastructure.references import media_for_draft, retained_elsewhere
from squid.core.media.models import (
    MediaArtifactObjectRecord,
    MediaArtifactRecord,
    MediaDraftReference,
    MediaProcessingJobRecord,
    MediaUploadRecord,
)
from squid.core.persistence.advisory_locks import (
    AdvisoryLockNamespace,
    lock_uuid,
)
from squid.core.persistence.queue import VISIBILITY_TIMEOUT, retry_delay
from squid.core.persistence.types import database_now
from squid.core.submissions.domain import DraftStatus
from squid.core.submissions.models.entities import SubmissionDraft
from squid.core.submissions.models.intake import SubmissionSuppliedAttachment

_retained_media = table(
    "build_retained_media",
    column("artifact_id"),
    column("build_id"),
    column("submission_status"),
    column("preview_ready"),
)


class PostgresMediaJobRepository(MediaJobRepository):
    """Persist uploads and accept worker results only for the current claim token.

    Methods use the caller's session and do not commit. Draft lifecycle locks
    serialize capacity changes; job tokens prevent an older worker from completing
    or failing work that has since been claimed again.
    """

    def __init__(self, active_session: Callable[[], AsyncSession]) -> None:
        self._active_session = active_session
        self._publications = PostgresArtifactPublicationRepository(active_session)

    async def mirror_content(
        self, build_id: int, mirror_id: UUID, *, approved_only: bool = True
    ) -> tuple[str, bytes] | None:
        row = (
            await self._active_session().execute(
                text("""
            SELECT m.content_type,m.content FROM build_image_mirrors m JOIN builds b ON b.id=m.build_id
            JOIN build_links l USING (build_id,url)
            WHERE m.build_id=:build AND m.id=:id AND (b.submission_status=1 OR NOT :approved_only) AND l.media_type='image' AND m.content IS NOT NULL
        """),
                {"build": build_id, "id": mirror_id, "approved_only": approved_only},
            )
        ).first()
        return (row.content_type, row.content) if row else None

    async def thumbnail_content(
        self, build_id: int, mirror_id: UUID, *, medium: bool, approved_only: bool = True
    ) -> bytes | None:
        return await self._active_session().scalar(
            text("""
            SELECT CASE WHEN :medium THEN m.medium_content ELSE m.thumbnail_content END FROM build_image_mirrors m
            JOIN builds b ON b.id = m.build_id
            JOIN build_links l ON l.build_id = m.build_id AND l.url = m.url
            WHERE m.build_id = :build AND m.id = :id
                AND (b.submission_status = 1 OR NOT :approved_only) AND l.media_type IN ('image', 'render', 'video')
        """),
            {"build": build_id, "id": mirror_id, "medium": medium, "approved_only": approved_only},
        )

    async def published_outputs(
        self, build_id: int, *, upload_id: UUID | None, approved_only: bool = True
    ) -> list[MediaArtifactRecord]:
        stmt = (
            select(MediaArtifactRecord)
            .join(_retained_media, _retained_media.c.artifact_id == MediaArtifactRecord.id)
            .options(with_expression(MediaArtifactRecord.preview_ready, _retained_media.c.preview_ready))
            .where(
                _retained_media.c.build_id == build_id,
                MediaArtifactRecord.content_type.in_(IMAGE_CONTENT_TYPES | VIDEO_CONTENT_TYPES),
            )
            .order_by(MediaArtifactRecord.id)
        )
        if approved_only:
            stmt = stmt.where(_retained_media.c.submission_status == BuildStatus.APPROVED)
        if upload_id is not None:
            stmt = stmt.where(MediaArtifactRecord.upload_id == upload_id)
        return list(await self._active_session().scalars(stmt))

    async def retained_preview_content(
        self, build_id: int, upload_id: UUID, *, medium: bool, approved_only: bool = True
    ) -> bytes | None:
        return await self._active_session().scalar(
            text("""
                SELECT CASE WHEN :medium THEN p.medium_content ELSE p.square_content END
                FROM build_retained_media m JOIN retained_media_previews p ON p.artifact_id = m.artifact_id
                WHERE m.build_id = :build_id AND m.upload_id = :upload_id
                    AND (m.submission_status = 1 OR NOT :approved_only) AND m.preview_ready
            """),
            {"build_id": build_id, "upload_id": upload_id, "medium": medium, "approved_only": approved_only},
        )

    async def claim_retained_previews(self) -> list[RetainedPreviewClaim]:
        rows = (
            await self._active_session().execute(
                text("""
                    -- A correlated retention probe scans the builds once per pending artifact.
                    WITH retained AS MATERIALIZED (
                        SELECT artifact_id FROM build_retained_media WHERE submission_status IN (0, 1)
                    ), pending AS (
                        SELECT a.id FROM media_artifacts a
                        LEFT JOIN retained_media_previews p ON p.artifact_id = a.id
                        WHERE a.role = 'output' AND a.content_type IN :content_types
                            AND a.id IN (SELECT artifact_id FROM retained)
                            AND (p.medium_content IS NULL OR p.preview_version < :version)
                            AND coalesce(p.attempts, 0) < 3
                            AND (p.retry_at IS NULL OR p.retry_at <= now())
                    ), claim AS (
                        INSERT INTO retained_media_previews (artifact_id, attempts, retry_at)
                        SELECT id, 1, now() + interval '10 minutes' FROM pending
                        ORDER BY id DESC LIMIT 8
                        ON CONFLICT (artifact_id) DO UPDATE SET
                            attempts = retained_media_previews.attempts + 1,
                            retry_at = now() + interval '10 minutes'
                        WHERE (retained_media_previews.medium_content IS NULL
                                OR retained_media_previews.preview_version < :version)
                            AND retained_media_previews.attempts < 3
                            AND retained_media_previews.retry_at <= now()
                        RETURNING artifact_id, attempts
                    )
                    -- A video is previewed from its thumbnail, a still from its middle.
                    SELECT a.id, coalesce(t.object_key, a.object_key), coalesce(t.byte_size, a.byte_size),
                        coalesce(t.sha256, a.sha256), claim.attempts
                    FROM claim JOIN media_artifacts a ON a.id = claim.artifact_id
                    LEFT JOIN media_artifacts t ON t.upload_id = a.upload_id AND t.role = 'video_thumbnail'
                    ORDER BY a.id DESC
                """).bindparams(bindparam("content_types", expanding=True)),
                {"content_types": sorted(IMAGE_CONTENT_TYPES | VIDEO_CONTENT_TYPES), "version": PREVIEW_VERSION},
            )
        ).all()
        return [RetainedPreviewClaim(*row) for row in rows]

    async def store_retained_previews(self, claim: RetainedPreviewClaim, square: bytes, medium: bytes) -> None:
        """Keep the previews and reset the attempts, so the next preview version gets its own three."""
        await self._active_session().execute(
            text("""
                UPDATE retained_media_previews
                SET square_content = :square, medium_content = :medium, preview_version = :version, attempts = 0
                WHERE artifact_id = :id AND attempts = :attempts
            """),
            {
                "id": claim.artifact_id,
                "attempts": claim.attempts,
                "square": square,
                "medium": medium,
                "version": PREVIEW_VERSION,
            },
        )

    @override
    async def stage_source(self, upload: MediaUploadMetadata) -> None:
        """Let the object sweeper recover this attempt if the uploader dies before registration."""
        await self._active_session().execute(
            insert(MediaArtifactObjectRecord).values(
                object_key=upload.source_object_key,
                byte_size=upload.source_byte_size,
                sha256=upload.source_sha256,
                first_upload_id=upload.id,
                last_upload_id=upload.id,
                available_at=database_now(after=MEDIA_ARTIFACT_PUBLICATION_LEASE),
            )
        )

    @override
    async def finish_source_staging(self, object_key: str) -> None:
        """Transfer cleanup to the upload row in the same commit that makes the job runnable."""
        key = await self._active_session().scalar(
            delete(MediaArtifactObjectRecord)
            .where(
                MediaArtifactObjectRecord.object_key == object_key,
                MediaArtifactObjectRecord.available_at > func.now(),
                MediaArtifactObjectRecord.attempts == 0,
                MediaArtifactObjectRecord.cleanup_claim_token.is_(None),
                MediaArtifactObjectRecord.deleted_at.is_(None),
            )
            .returning(MediaArtifactObjectRecord.object_key)
        )
        if key is None:
            msg = "Raw upload expired during registration."
            raise MediaJobArtifactError(msg)

    @override
    async def enqueue(
        self,
        upload: MediaUploadMetadata,
        limits: MediaLimits,
        *,
        authorization: MediaDraftUploadAuthorization,
    ) -> MediaEnqueueOutcome:
        """Reserve aggregate draft capacity, or accept an identical retry."""
        assert upload.draft_id is not None
        session = self._active_session()
        await lock_uuid(session, upload.id, namespace=AdvisoryLockNamespace.MEDIA_UPLOAD_REGISTRATION)
        draft_status, current = await self._lock_submission_draft(upload.draft_id, require_editable=False)
        if current.owner_account_id != authorization.owner_account_id:
            raise MediaDraftNotFoundError(upload.draft_id)
        if current.draft_revision != authorization.draft_revision:
            raise MediaDraftRevisionConflictError(expected=authorization.draft_revision, current=current.draft_revision)
        existing = await session.get(MediaUploadRecord, upload.id)
        if existing is not None:
            existing_job = await session.get(MediaProcessingJobRecord, upload.id)
            if existing_job is None:
                msg = "Persisted media upload is missing its processing job."
                raise RuntimeError(msg)
            if not _same_upload(existing, upload):
                raise MediaUploadConflictError(upload.id)
            return MediaEnqueueOutcome(created=False, status=existing_job.status)

        if draft_status not in {DraftStatus.EDITING, DraftStatus.NEEDS_ATTENTION}:
            raise MediaDraftStateConflictError(draft_status)
        intent = await session.get(SubmissionSuppliedAttachment, (upload.draft_id, upload.id))
        totals = (
            MediaBatchTotals()
            if intent is not None and intent.discarded
            else await self._active_totals(upload.draft_id)
        )
        candidate = MediaBatchTotals(
            image_count=totals.image_count + int(upload.kind is MediaKind.IMAGE),
            video_count=totals.video_count + int(upload.kind is MediaKind.VIDEO),
            source_bytes=totals.source_bytes + upload.source_byte_size,
            output_bytes=totals.output_bytes,
        )
        if violations := limits.batch_violations(candidate):
            raise MediaLimitExceededError(violations)
        session.add(
            MediaUploadRecord(
                id=upload.id,
                draft_id=upload.draft_id,
                kind=upload.kind,
                source_content_type=upload.source_content_type,
                source_byte_size=upload.source_byte_size,
                source_sha256=upload.source_sha256,
                source_object_key=upload.source_object_key,
            )
        )
        await session.flush()
        session.add(MediaProcessingJobRecord(upload_id=upload.id))
        session.add(
            MediaDraftReference(
                draft_id=upload.draft_id, upload_id=upload.id, discarded=intent is not None and intent.discarded
            )
        )
        if intent is None:
            await self._membership_changed(upload.draft_id)
        return MediaEnqueueOutcome(created=True, status=MediaJobStatus.PENDING)

    @override
    async def get(self, upload_id: UUID) -> MediaJobSnapshot | None:
        session = self._active_session()
        row = (
            await session.execute(
                select(MediaProcessingJobRecord, MediaUploadRecord)
                .join(MediaUploadRecord, MediaUploadRecord.id == MediaProcessingJobRecord.upload_id)
                .where(MediaProcessingJobRecord.upload_id == upload_id)
            )
        ).one_or_none()
        if row is None:
            return None
        artifacts = tuple(
            (
                await session.scalars(
                    select(MediaArtifactRecord)
                    .where(MediaArtifactRecord.upload_id == upload_id)
                    .order_by(MediaArtifactRecord.role)
                )
            ).all()
        )
        return _media_job_snapshot(row[0], row[1], artifacts)

    @override
    async def list_for_draft(self, draft_id: UUID) -> Sequence[MediaJobSnapshot]:
        session = self._active_session()
        rows = tuple(
            (
                await session.execute(
                    select(MediaProcessingJobRecord, MediaUploadRecord)
                    .join(MediaUploadRecord, MediaUploadRecord.id == MediaProcessingJobRecord.upload_id)
                    .where(media_for_draft(draft_id, include_discarded=True))
                    .order_by(MediaUploadRecord.created_at, MediaUploadRecord.id)
                )
            ).all()
        )
        upload_ids = [upload.id for _, upload in rows]
        artifacts = (
            tuple(
                (
                    await session.scalars(
                        select(MediaArtifactRecord)
                        .where(MediaArtifactRecord.upload_id.in_(upload_ids))
                        .order_by(MediaArtifactRecord.upload_id, MediaArtifactRecord.role)
                    )
                ).all()
            )
            if upload_ids
            else ()
        )
        discarded = set(
            await session.scalars(
                select(MediaDraftReference.upload_id).where(
                    MediaDraftReference.draft_id == draft_id,
                    MediaDraftReference.discarded.is_(True),
                )
            )
        )
        by_upload: dict[UUID, list[MediaArtifactRecord]] = {}
        for artifact in artifacts:
            by_upload.setdefault(artifact.upload_id, []).append(artifact)
        return tuple(
            replace(
                snapshot,
                upload=replace(snapshot.upload, draft_id=draft_id),
                status=MediaJobStatus.DISCARDED if upload.id in discarded else snapshot.status,
            )
            for job, upload in rows
            for snapshot in (_media_job_snapshot(job, upload, by_upload.get(upload.id, ())),)
        )

    @override
    async def discard(self, draft_id: UUID, upload_id: UUID) -> bool:
        """Discard this draft's reference and return whether the upload belongs to it.

        Another retained draft reference keeps the shared job alive. Otherwise,
        discard the job and clear its claim so cleanup can remove its objects.
        """
        session = self._active_session()
        await self._lock_submission_draft(draft_id)
        row = (
            await session.execute(
                select(MediaProcessingJobRecord, MediaUploadRecord)
                .join(MediaUploadRecord, MediaUploadRecord.id == MediaProcessingJobRecord.upload_id)
                .where(MediaProcessingJobRecord.upload_id == upload_id)
                .with_for_update(of=MediaProcessingJobRecord)
            )
        ).one_or_none()
        if row is None or not await session.scalar(
            select(MediaUploadRecord.id).where(
                MediaUploadRecord.id == upload_id, media_for_draft(draft_id, include_discarded=True)
            )
        ):
            return False
        reference = await session.get(MediaDraftReference, (draft_id, upload_id))
        if reference is None:
            reference = MediaDraftReference(draft_id=draft_id, upload_id=upload_id)
            session.add(reference)
        if reference.discarded:
            return True
        reference.discarded = True
        await self._membership_changed(draft_id)
        await session.flush()
        if await session.scalar(
            select(MediaUploadRecord.id).where(MediaUploadRecord.id == upload_id, retained_elsewhere(draft_id))
        ):
            return True
        job = row[0]
        if job.status is MediaJobStatus.DISCARDED:
            return True
        job.status = MediaJobStatus.DISCARDED
        job.claimed_at = None
        job.claim_token = None
        job.completed_at = None
        job.dead_at = None
        job.discarded_at = database_now()
        job.last_error = None
        return True

    @override
    async def attach(self, source_id: UUID, target_id: UUID, upload_id: UUID, limits: MediaLimits) -> bool:
        """Share one processing job, preserving per-draft capacity and discard authority."""
        session = self._active_session()
        owners: set[int] = set()
        for draft_id in sorted({source_id, target_id}):
            _, draft = await self._lock_submission_draft(draft_id, require_editable=draft_id == target_id)
            owners.add(draft.owner_account_id)
        if len(owners) != 1:
            raise MediaDraftNotFoundError(target_id)
        upload = await session.scalar(
            select(MediaUploadRecord)
            .where(MediaUploadRecord.id == upload_id, media_for_draft(source_id))
            .with_for_update()
        )
        if upload is None:
            return False
        job = await session.get(MediaProcessingJobRecord, upload_id)
        if job is None or job.status is MediaJobStatus.DISCARDED:
            return False
        if await session.get(MediaDraftReference, (source_id, upload_id)) is None:
            session.add(MediaDraftReference(draft_id=source_id, upload_id=upload_id))
            await session.flush()
        reference = await session.get(MediaDraftReference, (target_id, upload_id))
        intent = await session.get(SubmissionSuppliedAttachment, (target_id, upload_id))
        if intent is not None and intent.discarded:
            # The user removed this file while registration was in flight. Preserve the
            # reference for undo without restoring it to the draft or charging capacity.
            if reference is None:
                session.add(MediaDraftReference(draft_id=target_id, upload_id=upload_id, discarded=True))
            else:
                reference.discarded = True
            return True
        if reference is not None and not reference.discarded:
            return True
        await self._require_room(target_id, upload, limits)
        if reference is None:
            session.add(MediaDraftReference(draft_id=target_id, upload_id=upload_id))
        else:
            reference.discarded = False
        if intent is None:
            await self._membership_changed(target_id)
        return True

    async def _require_room(self, draft_id: UUID, upload: MediaUploadRecord, limits: MediaLimits) -> None:
        """Refuse a file that would take the draft past its counts or sizes."""
        totals = await self._active_totals(draft_id)
        outputs = await self._active_session().scalar(
            select(type_coerce(func.coalesce(func.sum(MediaArtifactRecord.byte_size), 0), Numeric())).where(
                MediaArtifactRecord.upload_id == upload.id,
                MediaArtifactRecord.role != MediaArtifactRole.REPORT,
            )
        )
        candidate = MediaBatchTotals(
            image_count=totals.image_count + int(upload.kind is MediaKind.IMAGE),
            video_count=totals.video_count + int(upload.kind is MediaKind.VIDEO),
            source_bytes=totals.source_bytes + upload.source_byte_size,
            output_bytes=totals.output_bytes + int(outputs or 0),
        )
        if violations := limits.batch_violations(candidate):
            raise MediaLimitExceededError(violations)

    @override
    async def queue_originals(self, limits: MediaLimits) -> int:
        """Queue each original waiting on a published build. Files that can't be published are left out."""
        session = self._active_session()
        issue = func.jsonb_array_elements(Build.extra_info["attachment_failures"]).table_valued("value")
        waiting = (
            select(issue.c.value.op("->>")("attachment_id"))
            .select_from(Build)
            .join(issue, true())
            .where(Build.submission_status == BuildStatus.APPROVED)
        )
        originals = await session.scalars(
            select(Attachment).where(
                Attachment.id.cast(Text).in_(waiting),
                ~exists(
                    select(MediaUploadRecord.id).where(
                        MediaUploadRecord.attachment_id == Attachment.id, MediaUploadRecord.draft_id.is_(None)
                    )
                ),
            )
        )
        uploads = [
            MediaUploadRecord(
                id=uuid4(),
                draft_id=None,
                attachment_id=original.id,
                kind=MediaKind.from_content_type(mime),
                source_content_type=mime,
                source_byte_size=original.byte_size,
                source_sha256=original.sha256,
                source_object_key=original.object_key,
                raw_deleted_at=Instant.now(),
            )
            for original in originals
            if (mime := preview_type(original.filename)) is not None
            and original.byte_size <= limits.max_file_bytes(MediaKind.from_content_type(mime))
        ]
        session.add_all(uploads)
        await session.flush()
        session.add_all(MediaProcessingJobRecord(upload_id=upload.id) for upload in uploads)
        await session.flush()
        return len(uploads)

    @override
    async def original_states(self, attachment_ids: Collection[str], limits: MediaLimits) -> dict[str, OriginalState]:
        """Say whether each original can be published. One that was never stored has failed."""
        rows = await self._active_session().execute(
            select(Attachment, MediaProcessingJobRecord.status)
            .outerjoin(
                MediaUploadRecord,
                (MediaUploadRecord.attachment_id == Attachment.id) & MediaUploadRecord.draft_id.is_(None),
            )
            .outerjoin(MediaProcessingJobRecord, MediaProcessingJobRecord.upload_id == MediaUploadRecord.id)
            .where(Attachment.id.cast(Text).in_(attachment_ids))
        )
        states = dict.fromkeys(attachment_ids, OriginalState.FAILED)
        for original, status in rows:
            mime = preview_type(original.filename)
            if mime is None:
                state = OriginalState.UNSUPPORTED
            elif original.byte_size > limits.max_file_bytes(MediaKind.from_content_type(mime)):
                state = OriginalState.TOO_LARGE
            elif status is MediaJobStatus.COMPLETED:
                state = OriginalState.READY
            elif status is MediaJobStatus.DEAD:
                state = OriginalState.FAILED
            else:
                state = OriginalState.PROCESSING
            states[str(original.id)] = state
        return states

    @override
    async def attach_original(self, draft_id: UUID, attachment_id: str, limits: MediaLimits, *, editing: bool) -> UUID:
        """Share a processed original with a draft, and return the upload to publish.

        `editing` adds it to an open draft's own files. Otherwise the draft is the one a published
        build came from, which a review gives the file without reopening it.
        """
        session = self._active_session()
        status, _ = await self._lock_submission_draft(draft_id, require_editable=False)
        upload = await session.scalar(
            select(MediaUploadRecord)
            .join(MediaProcessingJobRecord, MediaProcessingJobRecord.upload_id == MediaUploadRecord.id)
            .where(
                MediaUploadRecord.attachment_id.cast(Text) == attachment_id,
                MediaUploadRecord.draft_id.is_(None),
                MediaProcessingJobRecord.status == MediaJobStatus.COMPLETED,
            )
        )
        if upload is None:
            msg = "This file has not been processed, so it cannot be published."
            raise ValidationError(msg)
        reference = await session.get(MediaDraftReference, (draft_id, upload.id))
        # A file its author took out of the draft stays out when the split is repeated.
        if reference is not None and (editing or not reference.discarded):
            return upload.id
        if editing and status not in {DraftStatus.EDITING, DraftStatus.NEEDS_ATTENTION}:
            raise MediaDraftStateConflictError(status)
        await self._require_room(draft_id, upload, limits)
        if reference is None:
            session.add(MediaDraftReference(draft_id=draft_id, upload_id=upload.id))
        else:
            reference.discarded = False
        if editing:
            await self._membership_changed(draft_id)
        await session.flush()
        return upload.id

    @override
    async def claim(self, *, limit: int) -> Sequence[ClaimedMediaJob]:
        """Lease ready or abandoned work with a fresh token per row, drafts before waiting originals."""
        ready = or_(
            and_(
                MediaProcessingJobRecord.status == MediaJobStatus.PENDING,
                MediaProcessingJobRecord.available_at <= func.now(),
            ),
            and_(
                MediaProcessingJobRecord.status == MediaJobStatus.CLAIMED,
                MediaProcessingJobRecord.claimed_at < func.now() - VISIBILITY_TIMEOUT,
            ),
        )
        session = self._active_session()
        # Database time, matching the visibility timeout check above.
        claimed_at = await session.scalar(select(database_now()))
        assert claimed_at is not None
        rows = tuple(
            (
                await session.execute(
                    select(MediaProcessingJobRecord, MediaUploadRecord)
                    .join(MediaUploadRecord, MediaUploadRecord.id == MediaProcessingJobRecord.upload_id)
                    .where(ready)
                    .order_by(
                        MediaUploadRecord.draft_id.is_(None),
                        MediaProcessingJobRecord.available_at,
                        MediaProcessingJobRecord.upload_id,
                    )
                    .limit(limit)
                    .with_for_update(skip_locked=True, of=MediaProcessingJobRecord)
                )
            ).all()
        )
        claims: list[ClaimedMediaJob] = []
        for job, upload in rows:
            claim_token = uuid4()
            job.status = MediaJobStatus.CLAIMED
            job.claimed_at = claimed_at
            job.claim_token = claim_token
            claims.append(
                ClaimedMediaJob(
                    upload=_upload_metadata(upload),
                    attempts=job.attempts,
                    claimed_at=claimed_at,
                    claim_token=claim_token,
                )
            )
        await session.flush()
        return tuple(claims)

    @override
    async def heartbeat(self, job: ClaimedMediaJob) -> bool:
        """Renew a current job claim and its crash-recovery publication leases."""
        session = self._active_session()
        current = await session.scalar(
            select(MediaProcessingJobRecord)
            .where(MediaProcessingJobRecord.claimed_by(job.upload.id, job.claim_token))
            .with_for_update()
        )
        if current is None:
            return False
        current.claimed_at = database_now()
        await self._publications.renew(job)
        return True

    @override
    async def defer(self, job: ClaimedMediaJob, *, until: Instant) -> bool:
        """Release a cleanup-blocked claim without charging a failed attempt."""
        statement = (
            update(MediaProcessingJobRecord)
            .where(MediaProcessingJobRecord.claimed_by(job.upload.id, job.claim_token))
            .values(
                status=MediaJobStatus.PENDING,
                available_at=until,
                claimed_at=None,
                claim_token=None,
                completed_at=None,
                dead_at=None,
                discarded_at=None,
                last_error="artifact_cleanup_in_progress",
            )
        )
        session = self._active_session()
        outcome = cast(CursorResult[Any], await session.execute(statement))
        if outcome.rowcount:
            await self._publications.release_claim(job)
        return bool(outcome.rowcount)

    @override
    async def complete(
        self,
        job: ClaimedMediaJob,
        artifacts: Sequence[StoredMediaArtifact],
        limits: MediaLimits,
    ) -> bool:
        """Atomically persist outputs and complete the job if the claim is current."""
        _validate_completed_artifacts(job.upload.kind, artifacts)
        session = self._active_session()
        draft_id = job.upload.draft_id
        if draft_id is not None:
            await lock_uuid(session, draft_id, namespace=AdvisoryLockNamespace.SUBMISSION_DRAFT_LIFECYCLE)
        if not await self.track_artifacts(job, artifacts):
            return False
        attached = MediaBatchTotals() if draft_id is None else await self._active_totals(draft_id)
        proposed_output_bytes = sum(
            artifact.byte_size for artifact in artifacts if artifact.role is not MediaArtifactRole.REPORT
        )
        totals = MediaBatchTotals(output_bytes=attached.output_bytes + proposed_output_bytes)
        if violations := limits.batch_violations(totals):
            raise MediaLimitExceededError(violations)
        statement = (
            update(MediaProcessingJobRecord)
            .where(MediaProcessingJobRecord.claimed_by(job.upload.id, job.claim_token))
            .values(
                status=MediaJobStatus.COMPLETED,
                claimed_at=None,
                claim_token=None,
                completed_at=func.now(),
                dead_at=None,
                discarded_at=None,
                last_error=None,
            )
            .returning(MediaProcessingJobRecord.upload_id)
        )
        applied = await session.scalar(statement)
        if applied is None:
            return False
        session.add_all(
            MediaArtifactRecord(
                upload_id=job.upload.id,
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
        await self._publications.release_selected(job, artifacts)
        return True

    @override
    async def track_artifacts(
        self,
        job: ClaimedMediaJob,
        artifacts: Sequence[StoredMediaArtifact],
    ) -> bool:
        """Register possible object keys before upload and report whether the claim is current."""
        _validate_completed_artifacts(job.upload.kind, artifacts)
        return await self._publications.track(job, artifacts)

    @override
    async def release_artifacts(
        self,
        job: ClaimedMediaJob,
        artifacts: Sequence[StoredMediaArtifact],
    ) -> None:
        """Release exactly one claim's leases after its object-store writes have stopped."""
        await self._publications.release(job, artifacts)

    @override
    async def claim_artifact_cleanup(self, *, limit: int) -> tuple[ArtifactCleanupClaim, ...]:
        return await self._publications.claim_cleanup(limit=limit)

    @override
    async def resolve_artifact_cleanup(self, resolutions: Sequence[tuple[ArtifactCleanupClaim, str | None]]) -> None:
        await self._publications.resolve_cleanups(resolutions)

    @override
    async def fail(
        self,
        job: ClaimedMediaJob,
        error: str,
        *,
        max_attempts: int,
        terminal: bool,
    ) -> MediaJobFailureOutcome:
        """Release retryable work with backoff or retain a dead terminal row."""
        attempts = job.attempts + 1
        dead = terminal or attempts >= max_attempts
        values: dict[str, object] = {
            "attempts": attempts,
            "claimed_at": None,
            "claim_token": None,
            "last_error": error[:4000],
        }
        if dead:
            values.update(
                status=MediaJobStatus.DEAD,
                completed_at=None,
                dead_at=func.now(),
                discarded_at=None,
            )
        else:
            values.update(
                status=MediaJobStatus.PENDING,
                available_at=func.now() + retry_delay(attempts),
                completed_at=None,
                dead_at=None,
                discarded_at=None,
            )
        statement = (
            update(MediaProcessingJobRecord)
            .where(MediaProcessingJobRecord.claimed_by(job.upload.id, job.claim_token))
            .values(**values)
        )
        session = self._active_session()
        outcome = cast(CursorResult[Any], await session.execute(statement))
        applied = bool(outcome.rowcount)
        return MediaJobFailureOutcome(applied=applied, dead=dead and applied)

    async def _discard_unreferenced(self, *, limit: int) -> None:
        """End jobs whose file no draft keeps any more (see `draft_keeps_file`)."""
        session = self._active_session()
        unreferenced = select(MediaUploadRecord.id).where(
            exists(select(MediaDraftReference.upload_id).where(MediaDraftReference.upload_id == MediaUploadRecord.id)),
            ~retained_elsewhere(UUID(int=0)),
        )
        jobs = tuple(
            await session.scalars(
                select(MediaProcessingJobRecord)
                .where(
                    MediaProcessingJobRecord.upload_id.in_(unreferenced),
                    MediaProcessingJobRecord.status != MediaJobStatus.DISCARDED,
                )
                .order_by(MediaProcessingJobRecord.upload_id)
                .limit(limit)
                .with_for_update(skip_locked=True)
            )
        )
        for job in jobs:
            # A reference may have committed while we waited for the job lock.
            if await session.scalar(unreferenced.where(MediaUploadRecord.id == job.upload_id)) is None:
                continue
            job.status = MediaJobStatus.DISCARDED
            job.claim_token = None
            job.claimed_at = None
            job.completed_at = None
            job.dead_at = None
            job.discarded_at = database_now()
            job.last_error = None
        await session.flush()

    @override
    async def terminal_sources(self, *, limit: int) -> Sequence[TerminalMediaSource]:
        """Discard unreferenced jobs, then list raw objects of finished jobs not yet confirmed deleted."""
        session = self._active_session()
        await self._discard_unreferenced(limit=limit)
        rows = (
            await session.execute(
                select(MediaUploadRecord.id, MediaUploadRecord.source_object_key)
                .join(
                    MediaProcessingJobRecord,
                    MediaProcessingJobRecord.upload_id == MediaUploadRecord.id,
                )
                .where(
                    MediaUploadRecord.raw_deleted_at.is_(None),
                    MediaProcessingJobRecord.status.in_(
                        (
                            MediaJobStatus.COMPLETED,
                            MediaJobStatus.DEAD,
                            MediaJobStatus.DISCARDED,
                        )
                    ),
                )
                .order_by(MediaUploadRecord.created_at, MediaUploadRecord.id)
                .limit(limit)
            )
        ).all()
        return tuple(TerminalMediaSource(upload_id, object_key) for upload_id, object_key in rows)

    @override
    async def mark_source_deleted(self, source: TerminalMediaSource) -> bool:
        """Confirm an idempotent raw-object deletion only while the job is terminal."""
        terminal_job = exists(
            select(MediaProcessingJobRecord.upload_id).where(
                MediaProcessingJobRecord.upload_id == source.upload_id,
                MediaProcessingJobRecord.status.in_(
                    (
                        MediaJobStatus.COMPLETED,
                        MediaJobStatus.DEAD,
                        MediaJobStatus.DISCARDED,
                    )
                ),
            )
        )
        statement = (
            update(MediaUploadRecord)
            .where(
                MediaUploadRecord.id == source.upload_id,
                MediaUploadRecord.source_object_key == source.object_key,
                MediaUploadRecord.raw_deleted_at.is_(None),
                terminal_job,
            )
            .values(raw_deleted_at=func.now())
        )
        session = self._active_session()
        outcome = cast(CursorResult[Any], await session.execute(statement))
        return bool(outcome.rowcount)

    async def _membership_changed(self, draft_id: UUID) -> None:
        session = self._active_session()
        await session.execute(
            update(SubmissionDraft)
            .where(SubmissionDraft.id == draft_id)
            .values(
                revision=SubmissionDraft.revision + 1,
                status=DraftStatus.EDITING,
                preparation_issues=[],
                preparation_retry_at=None,
                updated_at=func.now(),
            )
        )

    async def _lock_submission_draft(
        self,
        draft_id: UUID,
        *,
        require_editable: bool = True,
    ) -> tuple[DraftStatus, MediaDraftUploadAuthorization]:
        session = self._active_session()
        await lock_uuid(session, draft_id, namespace=AdvisoryLockNamespace.SUBMISSION_DRAFT_LIFECYCLE)
        row = (
            await session.execute(
                select(SubmissionDraft.status, SubmissionDraft.owner_account_id, SubmissionDraft.revision)
                .where(SubmissionDraft.id == draft_id)
                .with_for_update()
            )
        ).one_or_none()
        if row is None:
            # Once the draft row is gone there is no owner against which a public mutation can be authorized.
            raise MediaDraftNotFoundError(draft_id)
        status, owner_account_id, revision = row
        if require_editable and DraftStatus(status) not in {DraftStatus.EDITING, DraftStatus.NEEDS_ATTENTION}:
            raise MediaDraftStateConflictError(status)
        return DraftStatus(status), MediaDraftUploadAuthorization(owner_account_id, revision)

    async def _active_totals(self, draft_id: UUID) -> MediaBatchTotals:
        session = self._active_session()
        active = (
            MediaJobStatus.PENDING,
            MediaJobStatus.CLAIMED,
            MediaJobStatus.COMPLETED,
        )
        row = (
            await session.execute(
                select(
                    func.count(MediaUploadRecord.id).filter(MediaUploadRecord.kind == MediaKind.IMAGE),
                    func.count(MediaUploadRecord.id).filter(MediaUploadRecord.kind == MediaKind.VIDEO),
                    type_coerce(func.coalesce(func.sum(MediaUploadRecord.source_byte_size), 0), Numeric()),
                )
                .join(
                    MediaProcessingJobRecord,
                    MediaProcessingJobRecord.upload_id == MediaUploadRecord.id,
                )
                .where(
                    media_for_draft(draft_id),
                    MediaProcessingJobRecord.status.in_(active),
                )
            )
        ).one()
        output_bytes = await session.scalar(
            select(type_coerce(func.coalesce(func.sum(MediaArtifactRecord.byte_size), 0), Numeric()))
            .join(MediaUploadRecord, MediaUploadRecord.id == MediaArtifactRecord.upload_id)
            .join(MediaProcessingJobRecord, MediaProcessingJobRecord.upload_id == MediaUploadRecord.id)
            .where(
                media_for_draft(draft_id),
                MediaProcessingJobRecord.status == MediaJobStatus.COMPLETED,
                MediaArtifactRecord.role != MediaArtifactRole.REPORT,
            )
        )
        return MediaBatchTotals(
            output_bytes=int(output_bytes or 0),
            image_count=row[0],
            video_count=row[1],
            source_bytes=int(row[2]),
        )


def _same_upload(record: MediaUploadRecord, upload: MediaUploadMetadata) -> bool:
    return (
        record.draft_id == upload.draft_id
        and record.kind is upload.kind
        and record.source_content_type == upload.source_content_type
        and record.source_byte_size == upload.source_byte_size
        and record.source_sha256 == upload.source_sha256
    )


def _upload_metadata(record: MediaUploadRecord) -> MediaUploadMetadata:
    return MediaUploadMetadata(
        id=record.id,
        draft_id=record.draft_id,
        kind=record.kind,
        source_content_type=record.source_content_type,
        source_byte_size=record.source_byte_size,
        source_sha256=record.source_sha256,
        source_object_key=record.source_object_key,
        created_at=record.created_at,
        raw_deleted_at=record.raw_deleted_at,
    )


def _stored_artifact(record: MediaArtifactRecord) -> StoredMediaArtifact:
    return StoredMediaArtifact(
        role=record.role,
        object_key=record.object_key,
        content_type=record.content_type,
        byte_size=record.byte_size,
        sha256=record.sha256,
        width=record.width,
        height=record.height,
    )


def _media_job_snapshot(
    job: MediaProcessingJobRecord,
    upload: MediaUploadRecord,
    artifacts: Sequence[MediaArtifactRecord],
) -> MediaJobSnapshot:
    return MediaJobSnapshot(
        upload=_upload_metadata(upload),
        status=job.status,
        attempts=job.attempts,
        available_at=job.available_at,
        claimed_at=job.claimed_at,
        claim_token=job.claim_token,
        completed_at=job.completed_at,
        dead_at=job.dead_at,
        discarded_at=job.discarded_at,
        last_error=job.last_error,
        artifacts=tuple(_stored_artifact(artifact) for artifact in artifacts),
    )


def _validate_completed_artifacts(kind: MediaKind, artifacts: Sequence[StoredMediaArtifact]) -> None:
    roles = [artifact.role for artifact in artifacts]
    expected = {MediaArtifactRole.OUTPUT, MediaArtifactRole.REPORT}
    if kind is MediaKind.VIDEO:
        expected.add(MediaArtifactRole.VIDEO_THUMBNAIL)
    if len(roles) != len(set(roles)) or set(roles) != expected:
        msg = f"Completed {kind.value} media requires exactly these artifacts: {sorted(expected)}."
        raise ValueError(msg)
