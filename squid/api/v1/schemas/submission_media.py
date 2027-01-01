"""Public transfer objects for account-owned draft media."""

from enum import StrEnum
from typing import Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from squid.core.media.application.jobs import MediaJobSnapshot
from squid.core.media.domain import MediaKind, MediaLimits
from squid.core.media.domain.jobs import MediaArtifactRole, MediaJobStatus


class StrictSchema(BaseModel):
    """Reject fields unknown to the published media contract."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class DraftMediaStatus(StrEnum):
    """Stable client states that do not expose worker claim details."""

    PROCESSING = "processing"
    COMPLETED = "completed"
    DEAD = "dead"
    DISCARDED = "discarded"


class DraftMediaArtifactRole(StrEnum):
    """Normalized visual outputs visible to a draft owner."""

    OUTPUT = "output"
    VIDEO_THUMBNAIL = "video_thumbnail"


class DraftMediaArtifactResponse(StrictSchema):
    """Dimensions, media type, and private content path of one normalized image, video, or thumbnail."""

    role: DraftMediaArtifactRole
    content_type: str
    width: int
    height: int
    url: str
    """Root-relative; it serves the bytes only to callers who can access the draft."""


class DraftMediaResponse(StrictSchema):
    """Upload status and normalized output metadata, excluding storage keys and worker details."""

    id: UUID
    draft_id: UUID
    kind: MediaKind
    status: DraftMediaStatus
    source_content_type: str
    artifacts: list[DraftMediaArtifactResponse]

    @classmethod
    def from_snapshot(cls, snapshot: MediaJobSnapshot) -> Self:
        """Convert worker state to the draft owner's media response.

        Pending and claimed jobs both appear as processing. Include visual outputs and
        thumbnails, but omit internal reports and storage details.
        """
        assert snapshot.upload.draft_id is not None
        status = {
            MediaJobStatus.PENDING: DraftMediaStatus.PROCESSING,
            MediaJobStatus.CLAIMED: DraftMediaStatus.PROCESSING,
            MediaJobStatus.COMPLETED: DraftMediaStatus.COMPLETED,
            MediaJobStatus.DEAD: DraftMediaStatus.DEAD,
            MediaJobStatus.DISCARDED: DraftMediaStatus.DISCARDED,
        }[snapshot.status]
        public_artifacts = sorted(
            (
                artifact
                for artifact in snapshot.artifacts
                if artifact.role in {MediaArtifactRole.OUTPUT, MediaArtifactRole.VIDEO_THUMBNAIL}
            ),
            key=lambda artifact: artifact.role.value,
        )
        return cls(
            id=snapshot.upload.id,
            draft_id=snapshot.upload.draft_id,
            kind=snapshot.upload.kind,
            status=status,
            source_content_type=snapshot.upload.source_content_type,
            artifacts=[
                DraftMediaArtifactResponse(
                    role=DraftMediaArtifactRole(artifact.role.value),
                    content_type=artifact.content_type,
                    width=_dimension(artifact.width),
                    height=_dimension(artifact.height),
                    url=(
                        f"/v1/submissions/drafts/{snapshot.upload.draft_id}/media/{snapshot.upload.id}"
                        f"/artifacts/{artifact.role.value}"
                    ),
                )
                for artifact in public_artifacts
            ],
        )


class DraftMediaLimitsResponse(StrictSchema):
    """Per-file size limits, and the counts and total bytes one draft may hold."""

    max_image_bytes: int
    max_video_bytes: int
    max_source_bytes: int
    max_images: int
    max_videos: int
    max_output_bytes: int
    max_schematic_bytes: int

    @classmethod
    def from_domain(cls, limits: MediaLimits, max_schematic_bytes: int) -> Self:
        return cls(
            max_image_bytes=limits.max_image_bytes,
            max_video_bytes=limits.max_video_bytes,
            max_source_bytes=limits.max_source_bytes,
            max_images=limits.max_images,
            max_videos=limits.max_videos,
            max_output_bytes=limits.max_output_bytes,
            max_schematic_bytes=max_schematic_bytes,
        )


class DraftMediaListResponse(StrictSchema):
    """The complete bounded media collection for one owned draft."""

    limits: DraftMediaLimitsResponse
    media: list[DraftMediaResponse]


def _dimension(value: int | None) -> int:
    if value is None:
        msg = "Public visual media artifacts must have dimensions."
        raise ValueError(msg)
    return value
