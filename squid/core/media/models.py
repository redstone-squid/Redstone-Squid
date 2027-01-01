"""Upload, processing, and object-retention records.

Each upload has one processing job and, after completion, artifact records
for its output files and report. Draft references let several drafts share that
job and discard their attachments independently. Artifact object records track
the stored bytes by key, while publication records protect ongoing writes from
cleanup before the job's artifact records exist.
"""

import uuid

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    ColumnElement,
    ForeignKey,
    ForeignKeyConstraint,
    Identity,
    Index,
    Integer,
    SmallInteger,
    Text,
    UniqueConstraint,
    and_,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, query_expression
from whenever import Instant

from squid.core.media.domain import MediaKind
from squid.core.media.domain.jobs import MediaArtifactRole, MediaJobStatus
from squid.core.persistence.base import Base
from squid.core.persistence.queue_models import DeadLetterColumns, QueueColumns
from squid.core.persistence.types import InstantUTC, StrEnumText


class MediaUploadRecord(Base, kw_only=True):
    """Immutable raw-upload metadata used to verify worker input."""

    __tablename__ = "media_uploads"
    __table_args__ = (
        CheckConstraint("kind IN ('image', 'video')", name="media_uploads_kind_check"),
        CheckConstraint("source_byte_size > 0", name="media_uploads_source_size_positive"),
        CheckConstraint(
            "source_sha256 ~ '^[0-9a-f]{64}$'",
            name="media_uploads_source_sha256_check",
        ),
        CheckConstraint(
            "char_length(source_content_type) BETWEEN 1 AND 255",
            name="media_uploads_content_type_length",
        ),
        ForeignKeyConstraint(["attachment_id", "source_sha256"], ["attachments.id", "attachments.sha256"]),
        CheckConstraint(
            "draft_id IS NOT NULL OR (attachment_id IS NOT NULL AND raw_deleted_at IS NOT NULL)",
            name="media_uploads_original_kept",
        ),
        UniqueConstraint("source_object_key", name="media_uploads_source_object_key_key"),
        Index("media_uploads_original_key", "attachment_id", unique=True, postgresql_where=text("draft_id IS NULL")),
        Index("media_uploads_draft_idx", "draft_id", "created_at"),
        Index(
            "media_uploads_raw_cleanup_idx",
            "created_at",
            postgresql_where=text("raw_deleted_at IS NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    draft_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    """Null for an original processed once for every build that may show it.

    The worker reads it in place, so raw_deleted_at is set from the start to keep cleanup away.
    """
    kind: Mapped[MediaKind] = mapped_column(StrEnumText(MediaKind), nullable=False)
    source_content_type: Mapped[str] = mapped_column(Text, nullable=False)
    source_byte_size: Mapped[int] = mapped_column(BigInteger, nullable=False)
    source_sha256: Mapped[str] = mapped_column(Text, nullable=False)
    attachment_id: Mapped[uuid.UUID | None] = mapped_column(default=None)
    source_object_key: Mapped[str] = mapped_column(Text, nullable=False)

    raw_deleted_at: Mapped[Instant | None] = mapped_column(InstantUTC(), default=None)
    created_at: Mapped[Instant] = mapped_column(
        InstantUTC(), nullable=False, server_default=func.now(), default_factory=Instant.now
    )


class MediaArtifactRecord(Base, kw_only=True):
    """Content-addressed normalized output, video thumbnail, or report metadata."""

    __tablename__ = "media_artifacts"
    __table_args__ = (
        UniqueConstraint("upload_id", "role", name="media_artifacts_upload_role_key"),
        CheckConstraint(
            "role IN ('output', 'video_thumbnail', 'report')",
            name="media_artifacts_role_check",
        ),
        CheckConstraint("byte_size > 0", name="media_artifacts_size_positive"),
        CheckConstraint(
            "sha256 ~ '^[0-9a-f]{64}$'",
            name="media_artifacts_sha256_check",
        ),
        CheckConstraint(
            "(role = 'report' AND width IS NULL AND height IS NULL) OR (role <> 'report' AND width > 0 AND height > 0)",
            name="media_artifacts_dimensions_by_role",
        ),
        Index("media_artifacts_sha256_idx", "sha256"),
        Index("media_artifacts_object_key_idx", "object_key"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True, init=False)
    upload_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("media_uploads.id", name="media_artifacts_upload_id_fkey", ondelete="CASCADE"),
        nullable=False,
    )
    role: Mapped[MediaArtifactRole] = mapped_column(StrEnumText(MediaArtifactRole), nullable=False)
    preview_ready: Mapped[bool | None] = query_expression()
    object_key: Mapped[str] = mapped_column(
        Text, ForeignKey("media_artifact_objects.object_key", name="media_artifacts_object_key_fkey"), nullable=False
    )
    content_type: Mapped[str] = mapped_column(Text, nullable=False)
    byte_size: Mapped[int] = mapped_column(BigInteger, nullable=False)
    sha256: Mapped[str] = mapped_column(Text, nullable=False)
    width: Mapped[int | None] = mapped_column(Integer, default=None)
    height: Mapped[int | None] = mapped_column(Integer, default=None)
    created_at: Mapped[Instant] = mapped_column(
        InstantUTC(), nullable=False, server_default=func.now(), default_factory=Instant.now
    )


class MediaArtifactObjectRecord(Base, kw_only=True):
    """Durable lifecycle and cleanup audit state for one content-addressed object."""

    __tablename__ = "media_artifact_objects"
    __table_args__ = (
        CheckConstraint("attempts >= 0", name="media_artifact_objects_attempts_nonnegative"),
        CheckConstraint(
            "sha256 ~ '^[0-9a-f]{64}$'",
            name="media_artifact_objects_sha256_check",
        ),
        CheckConstraint("byte_size > 0", name="media_artifact_objects_size_positive"),
        CheckConstraint(
            "(cleanup_claimed_at IS NULL) = (cleanup_claim_token IS NULL)",
            name="media_artifact_objects_cleanup_claim_shape",
        ),
        Index(
            "media_artifact_objects_cleanup_idx",
            "available_at",
            postgresql_where=text("deleted_at IS NULL"),
        ),
    )

    object_key: Mapped[str] = mapped_column(Text, primary_key=True)
    sha256: Mapped[str] = mapped_column(Text, nullable=False)
    byte_size: Mapped[int] = mapped_column(BigInteger, nullable=False)
    first_upload_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    last_upload_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    available_at: Mapped[Instant] = mapped_column(
        InstantUTC(), nullable=False, server_default=func.now(), default_factory=Instant.now
    )
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"), default=0)
    last_error: Mapped[str | None] = mapped_column(Text, default=None)
    deleted_at: Mapped[Instant | None] = mapped_column(InstantUTC(), default=None)
    cleanup_claimed_at: Mapped[Instant | None] = mapped_column(InstantUTC(), default=None)
    cleanup_claim_token: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), default=None)
    first_seen_at: Mapped[Instant] = mapped_column(
        InstantUTC(), nullable=False, server_default=func.now(), default_factory=Instant.now
    )
    last_seen_at: Mapped[Instant] = mapped_column(
        InstantUTC(), nullable=False, server_default=func.now(), default_factory=Instant.now
    )


class MediaArtifactPublicationRecord(Base, kw_only=True):
    """A crash-recoverable lease protecting one claim's in-flight object publication."""

    __tablename__ = "media_artifact_publications"
    __table_args__ = (
        CheckConstraint(
            "expires_at > created_at",
            name="media_artifact_publications_expiry_after_creation",
        ),
        Index("media_artifact_publications_expiry_idx", "expires_at"),
    )

    object_key: Mapped[str] = mapped_column(
        Text,
        ForeignKey(
            "media_artifact_objects.object_key",
            name="media_artifact_publications_object_key_fkey",
            ondelete="CASCADE",
        ),
        primary_key=True,
    )
    upload_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    claim_token: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    expires_at: Mapped[Instant] = mapped_column(InstantUTC(), nullable=False)
    created_at: Mapped[Instant] = mapped_column(
        InstantUTC(), nullable=False, server_default=func.now(), default_factory=Instant.now
    )
    renewed_at: Mapped[Instant] = mapped_column(
        InstantUTC(), nullable=False, server_default=func.now(), default_factory=Instant.now
    )


class MediaProcessingJobRecord(QueueColumns, DeadLetterColumns, Base, kw_only=True):
    """A processing request retained after completion, failure, or discard for cleanup and retries."""

    __tablename__ = "media_normalization_jobs"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'claimed', 'completed', 'dead', 'discarded')",
            name="media_normalization_jobs_status_check",
        ),
        CheckConstraint(
            "(status = 'pending' AND claimed_at IS NULL AND claim_token IS NULL "
            "AND completed_at IS NULL AND dead_at IS NULL AND discarded_at IS NULL) OR "
            "(status = 'claimed' AND claimed_at IS NOT NULL AND claim_token IS NOT NULL "
            "AND completed_at IS NULL AND dead_at IS NULL AND discarded_at IS NULL) OR "
            "(status = 'completed' AND claimed_at IS NULL AND claim_token IS NULL "
            "AND completed_at IS NOT NULL AND dead_at IS NULL AND discarded_at IS NULL) OR "
            "(status = 'dead' AND claimed_at IS NULL AND claim_token IS NULL "
            "AND completed_at IS NULL AND dead_at IS NOT NULL AND discarded_at IS NULL) OR "
            "(status = 'discarded' AND claimed_at IS NULL AND claim_token IS NULL "
            "AND completed_at IS NULL AND dead_at IS NULL AND discarded_at IS NOT NULL)",
            name="media_normalization_jobs_state_shape",
        ),
        Index(
            "media_normalization_jobs_ready_idx",
            "available_at",
            postgresql_where=text("status IN ('pending', 'claimed')"),
        ),
        Index(
            "media_normalization_jobs_terminal_idx",
            "upload_id",
            postgresql_where=text("status IN ('completed', 'dead', 'discarded')"),
        ),
    )

    upload_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("media_uploads.id", name="media_normalization_jobs_upload_id_fkey", ondelete="CASCADE"),
        primary_key=True,
    )
    status: Mapped[MediaJobStatus] = mapped_column(
        StrEnumText(MediaJobStatus),
        nullable=False,
        server_default=text("'pending'"),
        default=MediaJobStatus.PENDING,
    )
    completed_at: Mapped[Instant | None] = mapped_column(InstantUTC(), default=None)
    discarded_at: Mapped[Instant | None] = mapped_column(InstantUTC(), default=None)

    @classmethod
    def claimed_by(cls, upload_id: uuid.UUID, claim_token: uuid.UUID) -> ColumnElement[bool]:
        """Match only the worker that still owns this upload."""
        return and_(cls.upload_id == upload_id, cls.status == MediaJobStatus.CLAIMED, cls.claim_token == claim_token)


class MediaDraftReference(Base, kw_only=True):
    """One independently discardable draft reference to a shared processing job."""

    __tablename__ = "media_draft_references"
    __table_args__ = (Index("media_draft_references_upload_idx", "upload_id"),)

    draft_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("submission_drafts.id", ondelete="CASCADE"), primary_key=True
    )
    upload_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("media_uploads.id", ondelete="RESTRICT"), primary_key=True
    )
    discarded: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))


class BuildImageMirror(Base, kw_only=True):
    """A bounded copy of a linked image, or what a linked video's host says about it, kept as long as the link."""

    __tablename__ = "build_image_mirrors"
    __table_args__ = (
        UniqueConstraint("build_id", "url", name="build_image_mirrors_build_id_url_key"),
        ForeignKeyConstraint(["build_id", "url"], ["build_links.build_id", "build_links.url"], ondelete="CASCADE"),
    )
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, server_default=text("gen_random_uuid()"))
    build_id: Mapped[int] = mapped_column(BigInteger)
    url: Mapped[str] = mapped_column(Text)
    attempts: Mapped[int] = mapped_column(server_default=text("1"))
    retry_at: Mapped[Instant] = mapped_column(InstantUTC(), server_default=text("now() + interval '10 minutes'"))
    video_url: Mapped[str | None] = mapped_column(Text)
    """The video's own page, which a short link hides."""
    video_title: Mapped[str | None] = mapped_column(Text)
    cover_url: Mapped[str | None] = mapped_column(Text)
    public_url: Mapped[str | None] = mapped_column(Text)
    content: Mapped[bytes | None]
    content_type: Mapped[str | None] = mapped_column(Text)
    thumbnail_attempts: Mapped[int] = mapped_column(server_default=text("0"))
    thumbnail_retry_at: Mapped[Instant | None] = mapped_column(InstantUTC())
    thumbnail_url: Mapped[str | None] = mapped_column(Text)
    thumbnail_content: Mapped[bytes | None]
    medium_url: Mapped[str | None] = mapped_column(Text)
    medium_content: Mapped[bytes | None]
    preview_version: Mapped[int] = mapped_column(SmallInteger, server_default=text("0"))


class ImageMirrorHostCooldown(Base, kw_only=True):
    __tablename__ = "image_mirror_host_cooldowns"

    host: Mapped[str] = mapped_column(Text, primary_key=True)
    retry_at: Mapped[Instant] = mapped_column(InstantUTC())


class RetainedMediaPreview(Base, kw_only=True):
    """Bounded WebP previews and retry state for a retained output."""

    __tablename__ = "retained_media_previews"
    __table_args__ = {"comment": "Bounded WebP previews and retry state for a retained output."}

    artifact_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("media_artifacts.id", name="retained_media_previews_artifact_id_fkey", ondelete="CASCADE"),
        primary_key=True,
        autoincrement=False,
    )
    attempts: Mapped[int]
    retry_at: Mapped[Instant] = mapped_column(InstantUTC())
    square_content: Mapped[bytes | None]
    medium_content: Mapped[bytes | None]
    preview_version: Mapped[int] = mapped_column(SmallInteger, server_default=text("0"))
