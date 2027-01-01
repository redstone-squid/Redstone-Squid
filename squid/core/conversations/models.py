"""Stored conversations between staff and the people a review concerns."""

from uuid import UUID

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    ColumnElement,
    ForeignKey,
    Identity,
    Index,
    Text,
    and_,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column
from whenever import Instant

from squid.core.conversations.domain import Awaiting, EntryKind, EventKind, Subject
from squid.core.persistence.base import Base
from squid.core.persistence.types import InstantUTC, StrEnumText


class Conversation(Base, kw_only=True):
    """A build's own review, or one proposed edit to it, with who it waits on."""

    __tablename__ = "conversations"
    __table_args__ = (
        CheckConstraint("awaiting IN ('staff', 'author')", name="conversations_awaiting_check"),
        Index("conversations_build_key", "build_id", unique=True, postgresql_where=text("edit_submission_id IS NULL")),
        Index("conversations_awaiting_idx", "awaiting", "updated_at", postgresql_where=text("awaiting IS NOT NULL")),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True, init=False)
    build_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("builds.id", ondelete="CASCADE"))
    edit_submission_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("build_submissions.id", ondelete="CASCADE"), unique=True, default=None
    )
    """The proposed edit; None for the build's own review."""
    awaiting: Mapped[Awaiting | None] = mapped_column(StrEnumText(Awaiting), default=None)
    created_at: Mapped[Instant] = mapped_column(InstantUTC(), server_default=func.now(), init=False)
    updated_at: Mapped[Instant] = mapped_column(InstantUTC(), server_default=func.now(), init=False)

    @classmethod
    def about(cls, subject: Subject) -> ColumnElement[bool]:
        # Comparing with None renders IS NULL, which picks the build's own review.
        return and_(cls.build_id == subject.build_id, cls.edit_submission_id == subject.edit_submission_id)


class ConversationEntry(Base, kw_only=True):
    """A message, staff note or review event.

    Messages and events never change. A note typed in the case forum follows its Discord message
    when that is edited or deleted.
    """

    __tablename__ = "conversation_entries"
    __table_args__ = (
        CheckConstraint("kind IN ('message', 'note', 'event')", name="conversation_entries_kind_check"),
        CheckConstraint(
            "(kind = 'event') = (event IS NOT NULL) AND (kind = 'event' OR body IS NOT NULL)",
            name="conversation_entries_event_check",
        ),
        CheckConstraint(
            "event IN ('approved', 'rejected', 'changes_requested', 'resubmitted', 'reopened', 'edited')",
            name="conversation_entries_event_kind_check",
        ),
        CheckConstraint("NOT signed_as_staff OR from_staff", name="conversation_entries_signature_check"),
        CheckConstraint("char_length(body) <= 2000", name="conversation_entries_body_check"),
        CheckConstraint("field IS NULL OR kind <> 'event'", name="conversation_entries_field_check"),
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
    field: Mapped[str | None] = mapped_column(Text, default=None)
    """The edit-form field a message or note is about."""
    created_at: Mapped[Instant] = mapped_column(InstantUTC(), server_default=func.now(), init=False)


class ConversationThread(Base, kw_only=True):
    """The case forum post that mirrors a conversation on Discord."""

    __tablename__ = "conversation_threads"

    conversation_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("conversations.id", name="conversation_threads_conversation_id_fkey", ondelete="CASCADE"),
        primary_key=True,
    )
    thread_id: Mapped[int] = mapped_column(BigInteger, unique=True)
    created_at: Mapped[Instant] = mapped_column(InstantUTC(), server_default=func.now(), init=False)


class CaseStaffRoleHolder(Base, kw_only=True):
    """A Discord user the bot gave the case staff role, so it knows whom to take it from."""

    __tablename__ = "case_staff_role_holders"

    role_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    discord_user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)


class ConversationDelivery(Base, kw_only=True):
    """An entry's message in its case forum post.

    The row is written before the bot sends, so a restart resends with the same nonce rather
    than posting twice. `message_id` stays null until Discord accepts the message. A note typed
    in the forum is recorded as already delivered.
    """

    __tablename__ = "conversation_deliveries"

    entry_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("conversation_entries.id", name="conversation_deliveries_entry_id_fkey", ondelete="CASCADE"),
        primary_key=True,
    )
    thread_id: Mapped[int] = mapped_column(BigInteger)
    message_id: Mapped[int | None] = mapped_column(BigInteger, default=None, unique=True)
    created_at: Mapped[Instant] = mapped_column(InstantUTC(), server_default=func.now(), init=False)
