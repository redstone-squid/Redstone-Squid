"""SQLAlchemy models for synchronized submission drafts."""

import uuid
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    ColumnElement,
    ForeignKey,
    Identity,
    Index,
    Integer,
    Text,
    UniqueConstraint,
    func,
    or_,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column
from whenever import Instant

from squid.core.builds.domain.expansion import DoorParameterization
from squid.core.builds.form import SubmissionOrigin
from squid.core.builds.persistence_types import DoorParameterizationJSON
from squid.core.persistence.base import Base
from squid.core.persistence.types import InstantUTC, StrEnumText
from squid.core.submissions.domain import DraftStatus


class SubmissionDraft(Base, kw_only=True):
    """The compact current state of an account-owned submission draft."""

    __tablename__ = "submission_drafts"
    predecessor_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("builds.id"), default=None)
    iteration_note: Mapped[str | None] = mapped_column(Text, default=None)
    edit_source: Mapped[dict[str, object] | None] = mapped_column(JSONB(none_as_null=True), default=None)
    door_parameterization: Mapped[DoorParameterization | None] = mapped_column(DoorParameterizationJSON(), default=None)
    source_messages: Mapped[list[dict[str, object]]] = mapped_column(
        JSONB, default_factory=list, server_default=text("'[]'::jsonb")
    )
    source_files: Mapped[list[dict[str, object]]] = mapped_column(
        JSONB, default_factory=list, server_default=text("'[]'::jsonb")
    )
    source_issues: Mapped[list[str]] = mapped_column(JSONB, default_factory=list, server_default=text("'[]'::jsonb"))
    inference_run_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), default=None, index=True)
    __table_args__ = (
        CheckConstraint(
            "door_parameterization IS NULL OR (category = 'door' AND jsonb_typeof(door_parameterization) = 'object' "
            "AND door_parameterization->'schema_version' = '1'::jsonb) IS TRUE",
            name="submission_drafts_parameterization_check",
        ),
        CheckConstraint("schema_revision > 0", name="submission_drafts_schema_revision_positive"),
        CheckConstraint("revision >= 0", name="submission_drafts_revision_nonnegative"),
        CheckConstraint("NOT inferred OR origin = 'discord'", name="submission_drafts_inference_origin_check"),
        Index("submission_drafts_inferred_expiry_idx", "expires_at", postgresql_where=text("inferred")),
        CheckConstraint(
            "jsonb_typeof(preparation_issues) = 'array'", name="submission_drafts_preparation_issues_array"
        ),
        Index(
            "submission_drafts_preparation_ready_idx",
            "preparation_retry_at",
            postgresql_where=text("preparation_retry_at IS NOT NULL"),
        ),
        CheckConstraint(
            "origin IN ('discord', 'web', 'cli', 'paper', 'fabric')",
            name="submission_drafts_origin_check",
        ),
        CheckConstraint(
            "status IN ('editing', 'processing', 'needs_attention', 'submitted', 'expired')",
            name="submission_drafts_status_check",
        ),
        CheckConstraint(
            "source_installation_id IS NULL OR origin = 'paper'",
            name="submission_drafts_installation_requires_paper",
        ),
        CheckConstraint("expires_at > created_at", name="submission_drafts_expiry_after_creation"),
        Index("submission_drafts_owner_updated_idx", "owner_account_id", "updated_at"),
        Index(
            "submission_drafts_actor_idx",
            "submission_actor_account_id",
            postgresql_where=text("submission_actor_account_id IS NOT NULL"),
        ),
        Index(
            "submission_drafts_expiry_idx",
            "expires_at",
            postgresql_where=text("status IN ('editing', 'processing', 'needs_attention')"),
        ),
        Index(
            "submission_drafts_source_installation_idx",
            "source_installation_id",
            postgresql_where=text("source_installation_id IS NOT NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default_factory=uuid.uuid4)
    owner_account_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("accounts.id", name="submission_drafts_owner_account_id_fkey", ondelete="CASCADE"),
        nullable=False,
    )
    schema_id: Mapped[str] = mapped_column(Text, nullable=False)
    schema_revision: Mapped[int] = mapped_column(Integer, nullable=False)
    category: Mapped[str] = mapped_column(Text, nullable=False)
    revision: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"), default=0)
    status: Mapped[DraftStatus] = mapped_column(
        StrEnumText(DraftStatus),
        nullable=False,
        server_default=text("'editing'"),
        default=DraftStatus.EDITING,
    )
    answers: Mapped[dict[str, object]] = mapped_column(JSONB, nullable=False, default_factory=dict)
    preparation_issues: Mapped[list[dict[str, object]]] = mapped_column(
        JSONB, nullable=False, default_factory=list, server_default=text("'[]'::jsonb")
    )
    preparation_retry_at: Mapped[Instant | None] = mapped_column(InstantUTC(), default=None)
    preparation_attempt: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), default=None)
    submission_actor_account_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("accounts.id", ondelete="RESTRICT"),
        default=None,
    )
    origin: Mapped[SubmissionOrigin] = mapped_column(StrEnumText(SubmissionOrigin), nullable=False)
    inferred: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=text("false"))
    source_installation_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        default=None,
    )
    """Server-derived Paper installation retained independently of credential generations."""
    created_at: Mapped[Instant] = mapped_column(
        InstantUTC(), nullable=False, server_default=func.now(), default_factory=Instant.now
    )
    updated_at: Mapped[Instant] = mapped_column(
        InstantUTC(), nullable=False, server_default=func.now(), default_factory=Instant.now
    )
    expires_at: Mapped[Instant | None] = mapped_column(InstantUTC(), default=None)
    """When an unsubmitted draft expires; null for ingested drafts, which wait for staff indefinitely."""

    @classmethod
    def unexpired(cls, now: Instant | ColumnElement[Any]) -> ColumnElement[bool]:
        """Match drafts whose expiry has not passed at `now`, an instant or SQL time expression."""
        return or_(cls.expires_at.is_(None), cls.expires_at > now)

    @classmethod
    def started(cls) -> ColumnElement[bool]:
        """Match drafts that hold work: every draft except an edit draft nobody has changed yet.

        Opening a build's editor creates its edit draft, so an unchanged one takes no draft slot
        and stays out of draft lists. Every answer, file, or schematic change bumps the revision.
        """
        return or_(cls.edit_source.is_(None), cls.revision > 0)


class SubmissionDraftEditor(Base, kw_only=True):
    """An account the draft owner invited to edit answers; the owner itself is on the draft."""

    __tablename__ = "submission_draft_editors"
    __table_args__ = (Index("submission_draft_editors_account_idx", "account_id", "draft_id"),)

    draft_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("submission_drafts.id", name="submission_draft_editors_draft_id_fkey", ondelete="CASCADE"),
        primary_key=True,
    )
    account_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("accounts.id", name="submission_draft_editors_account_id_fkey", ondelete="CASCADE"),
        primary_key=True,
    )
    added_at: Mapped[Instant] = mapped_column(
        InstantUTC(), nullable=False, server_default=func.now(), default_factory=Instant.now
    )


class SubmissionDraftChange(Base, kw_only=True):
    """An immutable accepted field-operation batch used for retries and audit."""

    __tablename__ = "submission_draft_changes"
    __table_args__ = (
        UniqueConstraint("draft_id", "resulting_revision", name="submission_draft_changes_draft_revision_key"),
        UniqueConstraint("draft_id", "idempotency_key", name="submission_draft_changes_draft_idempotency_key"),
        CheckConstraint("base_revision >= 0", name="submission_draft_changes_base_revision_nonnegative"),
        CheckConstraint(
            "resulting_revision = base_revision + 1",
            name="submission_draft_changes_revision_sequence",
        ),
        CheckConstraint("jsonb_array_length(operations) > 0", name="submission_draft_changes_has_operations"),
        Index("submission_draft_changes_actor_idx", "actor_account_id", "applied_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True, init=False)
    draft_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("submission_drafts.id", name="submission_draft_changes_draft_id_fkey", ondelete="CASCADE"),
        nullable=False,
    )
    actor_account_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("accounts.id", name="submission_draft_changes_actor_account_id_fkey", ondelete="RESTRICT"),
        nullable=False,
    )
    base_revision: Mapped[int] = mapped_column(Integer, nullable=False)
    resulting_revision: Mapped[int] = mapped_column(Integer, nullable=False)
    client_instance_id: Mapped[str] = mapped_column(Text, nullable=False)
    idempotency_key: Mapped[str] = mapped_column(Text, nullable=False)
    operations: Mapped[list[dict[str, object]]] = mapped_column(JSONB, nullable=False)
    applied_at: Mapped[Instant] = mapped_column(
        InstantUTC(), nullable=False, server_default=func.now(), default_factory=Instant.now
    )
