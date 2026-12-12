"""Authoritative submission artifact readiness."""

from uuid import UUID

import pytest
from whenever import Instant

from squid.core.media.application.jobs import MediaJobSnapshot, MediaUploadMetadata, StoredMediaArtifact
from squid.core.media.domain import MediaKind
from squid.core.media.domain.jobs import MediaArtifactRole, MediaJobStatus
from squid.core.submissions.application.artifact_readiness import (
    AuthoritativeDraftArtifactReadiness,
    DraftSchematicSnapshot,
)
from squid.core.submissions.domain import (
    SchematicArtifactState,
    SubmissionAttentionIssue,
    SubmissionAttentionReason,
)

DRAFT_ID = UUID("00000000-0000-4000-8000-000000000601")
OTHER_DRAFT_ID = UUID("00000000-0000-4000-8000-000000000602")
NOW = Instant.parse_iso("2026-08-11T12:00:00Z")


class FakeMediaJobs:
    """Return supplied jobs without filtering, allowing tests to inject a wrong-draft repository result."""

    def __init__(self, jobs: tuple[MediaJobSnapshot, ...] = ()) -> None:
        self.jobs = jobs
        self.requested: list[UUID] = []

    async def list_for_draft(self, draft_id: UUID) -> tuple[MediaJobSnapshot, ...]:
        self.requested.append(draft_id)
        return self.jobs


class FakeSchematics:
    def __init__(self, snapshot: DraftSchematicSnapshot | None = None) -> None:
        self.snapshot = snapshot or DraftSchematicSnapshot(SchematicArtifactState.ABSENT)
        self.requested: list[UUID] = []

    async def read_for_draft(self, draft_id: UUID) -> DraftSchematicSnapshot:
        self.requested.append(draft_id)
        return self.snapshot


def _artifact(
    role: MediaArtifactRole,
    *,
    content_type: str,
    byte_size: int = 100,
    width: int | None = 16,
    height: int | None = 9,
) -> StoredMediaArtifact:
    return StoredMediaArtifact(
        role=role,
        object_key=f"private/{role.value}",
        content_type=content_type,
        byte_size=byte_size,
        sha256="a" * 64,
        width=width,
        height=height,
    )


def _completed_artifacts(kind: MediaKind) -> tuple[StoredMediaArtifact, ...]:
    artifacts = [
        _artifact(
            MediaArtifactRole.OUTPUT,
            content_type="image/png" if kind is MediaKind.IMAGE else "video/mp4",
        )
    ]
    if kind is MediaKind.VIDEO:
        artifacts.append(_artifact(MediaArtifactRole.VIDEO_THUMBNAIL, content_type="image/jpeg"))
    artifacts.append(
        _artifact(
            MediaArtifactRole.REPORT,
            content_type="application/json",
            width=None,
            height=None,
        )
    )
    return tuple(artifacts)


def _job(
    number: int,
    *,
    kind: MediaKind = MediaKind.IMAGE,
    status: MediaJobStatus = MediaJobStatus.COMPLETED,
    draft_id: UUID = DRAFT_ID,
    source_bytes: int = 100,
    artifacts: tuple[StoredMediaArtifact, ...] | None = None,
) -> MediaJobSnapshot:
    upload_id = UUID(f"00000000-0000-4000-8000-{number:012d}")
    completed = status is MediaJobStatus.COMPLETED
    claimed = status is MediaJobStatus.CLAIMED
    return MediaJobSnapshot(
        upload=MediaUploadMetadata(
            id=upload_id,
            draft_id=draft_id,
            kind=kind,
            source_content_type="image/png" if kind is MediaKind.IMAGE else "video/mp4",
            source_byte_size=source_bytes,
            source_sha256="b" * 64,
            source_object_key=f"private/raw/{number}",
        ),
        status=status,
        attempts=1,
        available_at=NOW,
        claimed_at=NOW if claimed else None,
        claim_token=UUID("00000000-0000-4000-8000-000000000699") if claimed else None,
        completed_at=NOW if completed else None,
        dead_at=NOW if status is MediaJobStatus.DEAD else None,
        discarded_at=NOW if status is MediaJobStatus.DISCARDED else None,
        last_error="rejected" if status is MediaJobStatus.DEAD else None,
        artifacts=_completed_artifacts(kind) if artifacts is None and completed else (artifacts or ()),
    )


async def test_pending_and_claimed_media_return_one_stable_processing_issue() -> None:
    readiness = await AuthoritativeDraftArtifactReadiness(
        FakeMediaJobs((_job(1, status=MediaJobStatus.PENDING), _job(2, status=MediaJobStatus.CLAIMED))),
        FakeSchematics(),
    ).assess(DRAFT_ID)

    assert readiness.issues == (SubmissionAttentionIssue("media", SubmissionAttentionReason.MEDIA_PROCESSING),)


async def test_dead_media_returns_a_stable_rejected_issue_without_diagnostics() -> None:
    readiness = await AuthoritativeDraftArtifactReadiness(
        FakeMediaJobs((_job(1, status=MediaJobStatus.DEAD),)),
        FakeSchematics(),
    ).assess(DRAFT_ID)

    assert readiness.normalized_media_upload_ids == ()
    assert readiness.issues == (SubmissionAttentionIssue("media", SubmissionAttentionReason.MEDIA_REJECTED),)


@pytest.mark.parametrize("kind", [MediaKind.IMAGE, MediaKind.VIDEO])
async def test_valid_completed_media_exposes_only_opaque_upload_ids(kind: MediaKind) -> None:
    job = _job(1, kind=kind)

    readiness = await AuthoritativeDraftArtifactReadiness(
        FakeMediaJobs((job,)),
        FakeSchematics(),
    ).assess(DRAFT_ID)

    assert readiness.normalized_media_upload_ids == (job.upload.id,)
    assert readiness.issues == ()
    assert not hasattr(readiness, "object_key")
    assert not hasattr(readiness, "sha256")


async def test_completed_video_requires_a_valid_thumbnail() -> None:
    artifacts = (
        _artifact(MediaArtifactRole.OUTPUT, content_type="video/mp4"),
        _artifact(MediaArtifactRole.REPORT, content_type="application/json", width=None, height=None),
    )

    readiness = await AuthoritativeDraftArtifactReadiness(
        FakeMediaJobs((_job(1, kind=MediaKind.VIDEO, artifacts=artifacts),)),
        FakeSchematics(),
    ).assess(DRAFT_ID)

    assert readiness.normalized_media_upload_ids == ()
    assert readiness.issues == (SubmissionAttentionIssue("media", SubmissionAttentionReason.MEDIA_REJECTED),)


async def test_wrong_draft_media_is_rejected_and_never_exposed() -> None:
    readiness = await AuthoritativeDraftArtifactReadiness(
        FakeMediaJobs((_job(1, draft_id=OTHER_DRAFT_ID),)),
        FakeSchematics(),
    ).assess(DRAFT_ID)

    assert readiness.normalized_media_upload_ids == ()
    assert readiness.issues == (SubmissionAttentionIssue("media", SubmissionAttentionReason.MEDIA_REJECTED),)


@pytest.mark.parametrize(
    "snapshot",
    [
        DraftSchematicSnapshot(SchematicArtifactState.PROCESSING),
        DraftSchematicSnapshot(SchematicArtifactState.REJECTED),
    ],
)
async def test_nonterminal_schematic_state_never_exposes_an_identifier(snapshot: DraftSchematicSnapshot) -> None:
    readiness = await AuthoritativeDraftArtifactReadiness(
        FakeMediaJobs(),
        FakeSchematics(snapshot),
    ).assess(DRAFT_ID)

    assert readiness.schematic_state is snapshot.state
    assert readiness.schematic_id is None
