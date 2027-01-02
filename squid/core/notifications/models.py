"""SQLAlchemy notification preference, inbox, and delivery models."""

import uuid
from collections.abc import Mapping
from typing import override

from sqlalchemy import (
    UUID,
    BigInteger,
    Boolean,
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Identity,
    Index,
    Integer,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.engine import Dialect
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import TypeDecorator
from whenever import Instant

from squid.core.edits.revisions import Revisioned
from squid.core.notifications.domain import (
    NotificationKind,
    RecordSubscriptionFilter,
    SubscriptionKind,
    SubscriptionTarget,
)
from squid.core.persistence.base import Base
from squid.core.persistence.mixins import AuditTimestampsMixin, CreatedAtMixin
from squid.core.persistence.queue_models import DeadLetterColumns, QueueColumns
from squid.core.persistence.types import InstantUTC, StrEnumText


class RecordFilterJSON(TypeDecorator[RecordSubscriptionFilter]):
    """Convert subscription filters to JSONB and validate them when reading."""

    impl = JSONB(none_as_null=True)
    cache_ok = True

    @override
    def process_bind_param(
        self, value: RecordSubscriptionFilter | None, dialect: Dialect
    ) -> Mapping[str, object] | None:
        return None if value is None else value.as_dict()

    @override
    def process_result_value(
        self, value: dict[str, object] | None, dialect: Dialect
    ) -> RecordSubscriptionFilter | None:
        return None if value is None else RecordSubscriptionFilter.from_dict(value)


class NotificationProfile(AuditTimestampsMixin, Revisioned, Base, kw_only=True):
    """Channel preferences for an account. Consent is recorded on the account itself."""

    __tablename__ = "notification_profiles"
    __table_args__ = (CheckConstraint("revision > 0", name="notification_profiles_revision_positive"),)

    account_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("accounts.id", name="notification_profiles_account_id_fkey", ondelete="CASCADE"),
        primary_key=True,
    )
    web_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"), default=False)
    dm_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"), default=False)
    dm_suspended_at: Mapped[Instant | None] = mapped_column(InstantUTC(), default=None)
    dm_locale: Mapped[str | None] = mapped_column(Text, default=None)
    """Language of the user's Discord client when they last used the bot. Kept only while DMs are on."""


class NotificationSubscription(CreatedAtMixin, Base, kw_only=True):
    """A creator, exact record, or structured record-filter subscription."""

    __tablename__ = "notification_subscriptions"
    __table_args__ = (
        CheckConstraint(
            "kind IN ('creator', 'record', 'record_filter', 'build_search')",
            name="notification_subscriptions_kind_check",
        ),
        CheckConstraint(
            "(kind = 'record_filter') = (filter IS NOT NULL)",
            name="notification_subscriptions_filter_complete",
        ),
        CheckConstraint(
            "(kind = 'creator') = (creator_id IS NOT NULL)", name="notification_subscriptions_creator_complete"
        ),
        CheckConstraint(
            "(kind = 'record') = (record_id IS NOT NULL)", name="notification_subscriptions_record_complete"
        ),
        CheckConstraint(
            "(record_id IS NULL) = (record_scope IS NULL)", name="notification_subscriptions_record_scope_complete"
        ),
        CheckConstraint(
            "(kind = 'build_search') = (search_query IS NOT NULL)", name="notification_subscriptions_search_complete"
        ),
        Index(
            "notification_subscriptions_search_key",
            "account_id",
            "search_query",
            unique=True,
            postgresql_where=text("enabled AND search_query IS NOT NULL"),
        ),
        Index("notification_subscriptions_creator_idx", "creator_id"),
        Index("notification_subscriptions_record_idx", "record_id"),
        Index("notification_subscriptions_account_idx", "account_id", "created_at"),
        Index(
            "notification_subscriptions_creator_key",
            "account_id",
            "creator_id",
            unique=True,
            postgresql_where=text("enabled AND creator_id IS NOT NULL"),
        ),
        Index(
            "notification_subscriptions_record_key",
            "account_id",
            "record_id",
            "record_scope",
            unique=True,
            postgresql_where=text("enabled AND record_id IS NOT NULL"),
        ),
        Index(
            "notification_subscriptions_filter_key",
            "account_id",
            "kind",
            "filter",
            unique=True,
            postgresql_where=text("enabled AND filter IS NOT NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True, default=None)
    account_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("accounts.id", name="notification_subscriptions_account_id_fkey", ondelete="CASCADE"),
        nullable=False,
    )
    kind: Mapped[SubscriptionKind] = mapped_column(StrEnumText(SubscriptionKind), nullable=False)
    creator_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), default=None)
    record_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("records.id", name="notification_subscriptions_record_id_fkey", ondelete="CASCADE"),
        default=None,
    )
    search_query: Mapped[str | None] = mapped_column(Text, default=None)
    record_filter: Mapped[RecordSubscriptionFilter | None] = mapped_column("filter", RecordFilterJSON(), default=None)
    record_scope: Mapped[str | None] = mapped_column(
        Text, default=None, comment="all_time, an alias name or a release ID; set for record follows."
    )
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"), default=True)

    @property
    def target(self) -> SubscriptionTarget:
        return SubscriptionTarget(
            self.kind, self.creator_id, self.record_id, self.record_filter, self.record_scope, self.search_query
        )


class InboxNotification(CreatedAtMixin, Revisioned, Base, kw_only=True):
    """An event-derived message for one recipient, shared by the web inbox and DM delivery."""

    __tablename__ = "notifications"
    __table_args__ = (
        CheckConstraint("revision > 0", name="notifications_revision_positive"),
        CheckConstraint(
            "kind IN ('build_confirmed', 'build_denied', 'creator_build_confirmed', 'draft_shared', "
            "'record_gained', 'record_retired', 'staff_build_submitted', 'search_match', "
            "'case_update', 'staff_case_reply', 'suggestion_resolved', 'record_alias_changed')",
            name="notifications_kind_check",
        ),
        UniqueConstraint("source_key", name="notifications_source_key_key"),
        UniqueConstraint("id", "account_id", name="notifications_id_account_key"),
        Index("notifications_account_inbox_idx", "account_id", "id"),
        Index("notifications_created_idx", "created_at"),
        # Deleting a domain event cascades into its notifications.
        Index("notifications_event_idx", "event_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True, default=None)
    account_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("accounts.id", name="notifications_account_id_fkey", ondelete="CASCADE"),
        nullable=False,
        default=None,
    )
    event_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("domain_events.id", name="notifications_event_id_fkey", ondelete="CASCADE"),
        nullable=False,
        default=None,
    )
    source_key: Mapped[str] = mapped_column(Text, nullable=False, default="")
    kind: Mapped[NotificationKind] = mapped_column(StrEnumText(NotificationKind), nullable=False)
    payload: Mapped[dict[str, object]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb"), default_factory=dict
    )
    web_visible: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    read_at: Mapped[Instant | None] = mapped_column(InstantUTC(), default=None)


class NotificationDeliveryRecord(QueueColumns, DeadLetterColumns, Base, kw_only=True):
    """A queued Discord DM retained across retries and after successful or terminal delivery."""

    __tablename__ = "notification_deliveries"
    __table_args__ = (
        ForeignKeyConstraint(
            ("notification_id", "account_id"),
            ("notifications.id", "notifications.account_id"),
            name="notification_deliveries_notification_owner_fkey",
            ondelete="CASCADE",
            deferrable=True,
            initially="DEFERRED",
        ),
        Index("notification_deliveries_account_idx", "account_id"),
        UniqueConstraint("notification_id", name="notification_deliveries_notification_id_key"),
        CheckConstraint("generation > 0", name="notification_deliveries_generation_positive"),
        Index(
            "notification_deliveries_ready_idx",
            "available_at",
            postgresql_where=text("claimed_at IS NULL AND dead_at IS NULL AND sent_at IS NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True, default=None)
    notification_id: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
    )
    account_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("accounts.id", name="notification_deliveries_account_id_fkey", ondelete="CASCADE"),
        nullable=False,
    )
    generation: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("1"), default=1)
    nonce: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), nullable=False, server_default=text("gen_random_uuid()"), default_factory=uuid.uuid4
    )
    sent_at: Mapped[Instant | None] = mapped_column(InstantUTC(), default=None)
    # NULL means no follow is required or the delivery predates follow tracking.
    subscription_ids: Mapped[list[int] | None] = mapped_column(ARRAY(BigInteger), default=None)
