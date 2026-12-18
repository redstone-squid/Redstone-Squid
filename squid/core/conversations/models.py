"""Stored conversations between staff and the people a review concerns."""

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    ForeignKey,
    Identity,
    Index,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column
from whenever import Instant

from squid.core.conversations.domain import Awaiting, EntryKind, EventKind, SubjectKind
from squid.core.persistence.base import Base
from squid.core.persistence.types import InstantUTC, StrEnumText


class Conversation(Base, kw_only=True):
    """One review subject's timeline, with who it waits on."""

    __tablename__ = "conversations"
    __table_args__ = (
        UniqueConstraint("subject_kind", "subject_key", name="conversations_subject_key"),
        CheckConstraint("subject_kind IN ('build', 'build_edit')", name="conversations_subject_kind_check"),
        CheckConstraint("awaiting IN ('staff', 'author')", name="conversations_awaiting_check"),
        CheckConstraint(
            "decision IN ('approved', 'rejected', 'changes_requested')", name="conversations_decision_check"
        ),
        Index("conversations_awaiting_idx", "awaiting", "updated_at", postgresql_where=text("awaiting IS NOT NULL")),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True, init=False)
    subject_kind: Mapped[SubjectKind] = mapped_column(StrEnumText(SubjectKind))
    subject_key: Mapped[str] = mapped_column(Text)
    awaiting: Mapped[Awaiting | None] = mapped_column(StrEnumText(Awaiting), default=None)
    decision: Mapped[EventKind | None] = mapped_column(StrEnumText(EventKind), default=None)
    """The staff decision in force; None while staff have not decided."""
    created_at: Mapped[Instant] = mapped_column(InstantUTC(), server_default=func.now(), init=False)
    updated_at: Mapped[Instant] = mapped_column(InstantUTC(), server_default=func.now(), init=False)


class ConversationEntry(Base, kw_only=True):
    """A message, staff note or review event, never changed once written."""

    __tablename__ = "conversation_entries"
    __table_args__ = (
        CheckConstraint("kind IN ('message', 'note', 'event')", name="conversation_entries_kind_check"),
        CheckConstraint(
            "(kind = 'event') = (event IS NOT NULL) AND (kind = 'event' OR body IS NOT NULL)",
            name="conversation_entries_event_check",
        ),
        CheckConstraint(
            "event IN ('approved', 'rejected', 'changes_requested', 'resubmitted', 'reopened')",
            name="conversation_entries_event_kind_check",
        ),
        CheckConstraint("NOT signed_as_staff OR from_staff", name="conversation_entries_signature_check"),
        CheckConstraint("char_length(body) <= 2000", name="conversation_entries_body_check"),
        Index("conversation_entries_conversation_idx", "conversation_id", "id"),
        Index("conversation_entries_author_idx", "author_account_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True, init=False)
    conversation_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("conversations.id", ondelete="CASCADE"))
    kind: Mapped[EntryKind] = mapped_column(StrEnumText(EntryKind))
    event: Mapped[EventKind | None] = mapped_column(StrEnumText(EventKind), default=None)
    author_account_id: Mapped[int | None] = mapped_column(ForeignKey("accounts.id", ondelete="SET NULL"), default=None)
    """None when Squid wrote the entry itself."""
    from_staff: Mapped[bool] = mapped_column(Boolean, default=False)
    signed_as_staff: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    """Shown to participants as "Staff" rather than by name."""
    body: Mapped[str | None] = mapped_column(Text, default=None)
    reasons: Mapped[list[dict[str, object]]] = mapped_column(
        JSONB, default_factory=list, server_default=text("'[]'::jsonb")
    )
    revision: Mapped[int | None] = mapped_column(BigInteger, default=None)
    """The build revision an event concerns."""
    created_at: Mapped[Instant] = mapped_column(InstantUTC(), server_default=func.now(), init=False)
