"""SQLAlchemy server settings models."""

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Float,
    ForeignKey,
    Integer,
    SmallInteger,
    Text,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column
from whenever import Instant

from squid.core.edits.revisions import Revisioned
from squid.core.persistence.base import Base
from squid.core.persistence.types import InstantUTC


class ServerSetting(Revisioned, Base):
    """Settings for a Discord server."""

    __tablename__ = "server_settings"
    __table_args__ = (CheckConstraint("revision > 0", name="server_settings_revision_positive"),)
    # Discord assigns guild IDs. Disable autoincrement so SQLAlchemy does not
    # create a sequence for this integer primary key.
    server_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    smallest_channel_id: Mapped[int | None] = mapped_column(BigInteger, unique=True, default=None)
    fastest_channel_id: Mapped[int | None] = mapped_column(BigInteger, unique=True, default=None)
    first_channel_id: Mapped[int | None] = mapped_column(BigInteger, unique=True, default=None)
    builds_channel_id: Mapped[int | None] = mapped_column(BigInteger, default=None)
    voting_channel_id: Mapped[int | None] = mapped_column(BigInteger, default=None)
    in_server: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"), default=True)
    locale: Mapped[str | None] = mapped_column(Text, nullable=True, default=None)
    """Admin-configured language override, e.g. "en" or "zh-CN". Falls back to Discord's guild/user locale when unset."""


class RuntimeSetting(Revisioned, Base):
    """Singleton containing global defaults and owner-guild community routing."""

    __tablename__ = "runtime_settings"
    __table_args__ = (
        CheckConstraint("id = 1", name="runtime_settings_singleton"),
        CheckConstraint("revision > 0", name="runtime_settings_revision_positive"),
        CheckConstraint("welcome_forward_chance BETWEEN 0 AND 1", name="runtime_settings_chance"),
        CheckConstraint("notification_retention_days BETWEEN 1 AND 3650", name="runtime_settings_retention"),
        CheckConstraint("changes_response_days BETWEEN 1 AND 365", name="runtime_settings_changes_response"),
        CheckConstraint(
            "build_vote_quorum > 0 AND delete_vote_quorum > 0 AND build_vote_staff_days BETWEEN 1 AND 365",
            name="runtime_settings_vote_closure",
        ),
        CheckConstraint(
            "build_vote_pass_threshold > 0 AND build_vote_fail_threshold < 0 "
            "AND delete_vote_pass_threshold > 0 AND delete_vote_fail_threshold < 0",
            name="runtime_settings_thresholds",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    title_baseline: Mapped[tuple[int, ...]] = mapped_column(
        ARRAY(BigInteger, as_tuple=True), nullable=False, server_default=text("'{}'")
    )
    welcome_forward_chance: Mapped[float] = mapped_column(Float, nullable=False)
    welcome_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False)
    redstoner_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False)
    build_vote_pass_threshold: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    build_vote_fail_threshold: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    delete_vote_pass_threshold: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    delete_vote_fail_threshold: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    build_vote_quorum: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default=text("5"))
    delete_vote_quorum: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default=text("3"))
    build_vote_staff_days: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default=text("7"))
    notification_retention_days: Mapped[int] = mapped_column(Integer, nullable=False)
    redstoner_starboard_author_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    redstoner_starboard_channel_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    redstoner_role_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    redstoner_corner_channel_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    redstoner_announcement_channel_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    welcome_channel_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    welcome_relay_channel_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    version_tracker_channel_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    build_log_channel_ids: Mapped[list[int]] = mapped_column(ARRAY(BigInteger), nullable=False)
    case_forum_channel_ids: Mapped[tuple[int, ...]] = mapped_column(
        ARRAY(BigInteger, as_tuple=True), nullable=False, server_default=text("'{}'")
    )
    case_staff_role_ids: Mapped[tuple[int, ...]] = mapped_column(
        ARRAY(BigInteger, as_tuple=True), nullable=False, server_default=text("'{}'")
    )
    changes_response_days: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("30"))


class DiscordLocalePreference(Base):
    """Language for private bot replies to a Discord user."""

    __tablename__ = "discord_locale_preferences"
    discord_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    locale: Mapped[str] = mapped_column(Text)


class DiscordTitlePreference(Base):
    """Title preference for a Discord identity without a linked account."""

    __tablename__ = "discord_title_preferences"
    discord_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    title_baseline: Mapped[tuple[int, ...]] = mapped_column(ARRAY(BigInteger, as_tuple=True), nullable=False)


class RuntimeSettingChange(Base):
    """An administrator's committed change, including before and after snapshots."""

    __tablename__ = "runtime_setting_changes"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, init=False)
    actor_account_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("accounts.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    """Internal account that made the edit; retained as null if that account is deleted."""
    changed_at: Mapped[Instant] = mapped_column(InstantUTC(), server_default=func.now(), nullable=False, init=False)
    before: Mapped[dict[str, object]] = mapped_column(JSONB, nullable=False)
    after: Mapped[dict[str, object]] = mapped_column(JSONB, nullable=False)
