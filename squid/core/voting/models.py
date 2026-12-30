"""Store voting sessions, their options, and the ballots cast in them.

A VoteSession holds the shared status and outcome. Its kind selects a build,
deletion, or poll record for the question being decided. VoteSessionOption rows
capture the options and their multipliers; VoteSessionOptionAlias rows map emojis
to them on Discord cards. Vote rows hold the options on each voter's current ballot,
and VoteBallotEvent rows record every change to it, in the same transaction.

Discord messages displaying a voting session are linked through DiscordPost in
the messages package. Multiple messages therefore share the same ballots.
"""

from typing import Any
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Identity,
    Index,
    SmallInteger,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship
from whenever import Instant

from squid.core.errors import JSONValue
from squid.core.persistence.base import Base
from squid.core.persistence.types import InstantUTC, StrEnumText
from squid.core.voting.domain import (
    BallotChange,
    PollScope,
    Thresholds,
    VoteChoice,
    VoteKind,
    VoteSessionResult,
    VoteStatus,
    VoteVisibility,
)

_KIND_VALUES = ", ".join(f"'{kind.value}'" for kind in VoteKind)
_CHOICE_VALUES = ", ".join(f"'{choice.value}'" for choice in VoteChoice)
_STATUS_VALUES = ", ".join(f"'{status.value}'" for status in VoteStatus)
_RESULT_VALUES = ", ".join(f"'{result.value}'" for result in VoteSessionResult)
_VISIBILITY_VALUES = ", ".join(f"'{visibility.value}'" for visibility in VoteVisibility)

_BALLOT_CHANGE_VALUES = ", ".join(f"'{change.value}'" for change in BallotChange)
_SCOPE_VALUES = ", ".join(f"'{scope.value}'" for scope in PollScope)

THRESHOLD_CONSTRAINT = (
    "CASE WHEN kind = 'generic'"
    " THEN pass_threshold IS NULL AND fail_threshold IS NULL AND quorum IS NULL"
    " ELSE pass_threshold IS NOT NULL AND fail_threshold IS NOT NULL AND quorum IS NOT NULL"
    " AND pass_threshold > 0 AND fail_threshold < 0 AND quorum > 0"
    " END"
)
"""Require score thresholds and a quorum for build reviews, and none for generic polls.

Explicit null checks matter: PostgreSQL CHECK constraints accept NULL results,
so sign comparisons alone would allow a threshold vote with missing thresholds.
"""


class VoteSession(Base, kw_only=True):
    """A voting session for a build review or a generic poll."""

    __tablename__ = "vote_sessions"
    __table_args__ = (
        Index("vote_sessions_author_idx", "author_account_id"),
        CheckConstraint(THRESHOLD_CONSTRAINT, name="vote_sessions_threshold_kind_check"),
        CheckConstraint(f"kind = ANY (ARRAY[{_KIND_VALUES}])", name="vote_sessions_kind_check"),
        CheckConstraint(f"status = ANY (ARRAY[{_STATUS_VALUES}])", name="vote_sessions_status_check"),
        CheckConstraint(f"result = ANY (ARRAY[{_RESULT_VALUES}])", name="vote_sessions_result_check"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True, init=False)
    status: Mapped[VoteStatus] = mapped_column(StrEnumText(VoteStatus), nullable=False)
    result: Mapped[VoteSessionResult] = mapped_column(
        StrEnumText(VoteSessionResult), nullable=False, server_default=text("'pending'::text")
    )
    """Pending until closure; threshold outcomes are approved or denied, and other closures are cancelled."""
    author_account_id: Mapped[int] = mapped_column(
        ForeignKey("accounts.id", name="vote_sessions_author_account_id_fkey", ondelete="RESTRICT"),
        nullable=False,
    )
    kind: Mapped[VoteKind] = mapped_column(StrEnumText(VoteKind), nullable=False)
    pass_threshold: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    """Positive net score required for approval, or None for a generic poll."""
    fail_threshold: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    """Negative net score required for denial, or None for a generic poll."""
    quorum: Mapped[int | None] = mapped_column(SmallInteger, nullable=True, default=None)
    """Ballots required before either threshold decides, or None for a generic poll."""
    closed_at: Mapped[Instant | None] = mapped_column(InstantUTC(), default=None)
    staff_review_at: Mapped[Instant | None] = mapped_column(InstantUTC(), nullable=True, default=None)
    """When a build review still open goes to staff to decide; None for other kinds."""
    created_at: Mapped[Instant] = mapped_column(
        InstantUTC(), nullable=False, server_default=func.now(), default_factory=Instant.now
    )
    decided_by_staff: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"), default=False)
    """Whether staff closed the session with their own result rather than its tally deciding."""

    votes: Mapped[list[Vote]] = relationship(
        back_populates="vote_session", default_factory=list, lazy="raise_on_sql", init=False, repr=False
    )
    options: Mapped[list[VoteSessionOption]] = relationship(
        back_populates="vote_session",
        default_factory=list,
        lazy="raise_on_sql",
        order_by="VoteSessionOption.position",
        init=False,
        repr=False,
    )
    aliases: Mapped[list[VoteSessionOptionAlias]] = relationship(
        default_factory=list,
        lazy="raise_on_sql",
        primaryjoin="VoteSession.id == foreign(VoteSessionOptionAlias.vote_session_id)",
        order_by="VoteSessionOptionAlias.position",
        viewonly=True,
        init=False,
        repr=False,
    )

    @property
    def thresholds(self) -> Thresholds | None:
        if self.pass_threshold is None or self.fail_threshold is None or self.quorum is None:
            return None
        return Thresholds(self.pass_threshold, self.fail_threshold, self.quorum)


class VoteSessionOption(Base, kw_only=True):
    """An option captured for one vote session."""

    __tablename__ = "vote_session_options"
    __table_args__ = (
        CheckConstraint(f"choice IN ({_CHOICE_VALUES})", name="vote_session_options_choice_check"),
        CheckConstraint(
            "multiplier > 0 AND multiplier != 'Infinity'::double precision AND multiplier != 'NaN'::double precision",
            name="vote_session_options_multiplier_check",
        ),
        CheckConstraint("position >= 0", name="vote_session_options_position_check"),
        {"comment": "Ordered options and positive weight multipliers captured for each vote session."},
    )

    vote_session_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey(
            "vote_sessions.id",
            name="vote_session_options_vote_session_id_fkey",
            ondelete="CASCADE",
            onupdate="CASCADE",
        ),
        primary_key=True,
    )
    identifier: Mapped[str] = mapped_column(Text, primary_key=True)
    choice: Mapped[VoteChoice] = mapped_column(StrEnumText(VoteChoice), nullable=False)
    label: Mapped[str | None] = mapped_column(Text, nullable=True, default=None)
    multiplier: Mapped[float] = mapped_column(Float, nullable=False, server_default=text("1.0"), default=1.0)
    position: Mapped[int] = mapped_column(SmallInteger, nullable=False)

    vote_session: Mapped[VoteSession] = relationship(back_populates="options", lazy="raise_on_sql", repr=False)


class VoteSessionOptionAlias(Base, kw_only=True):
    """An emoji that selects a session option on one guild's cards, or every guild's when guild_id is None."""

    __tablename__ = "vote_session_option_aliases"
    __table_args__ = (
        ForeignKeyConstraint(
            ["vote_session_id", "option_identifier"],
            ["vote_session_options.vote_session_id", "vote_session_options.identifier"],
            name="vote_session_option_aliases_option_fkey",
            ondelete="CASCADE",
            onupdate="CASCADE",
        ),
        UniqueConstraint(
            "vote_session_id",
            "guild_id",
            "emoji",
            name="vote_session_option_aliases_emoji_key",
            postgresql_nulls_not_distinct=True,
        ),
        UniqueConstraint(
            "vote_session_id",
            "guild_id",
            "position",
            name="vote_session_option_aliases_position_key",
            postgresql_nulls_not_distinct=True,
        ),
        CheckConstraint("position >= 0", name="vote_session_option_aliases_position_check"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True, init=False)
    vote_session_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    option_identifier: Mapped[str] = mapped_column(Text, nullable=False)
    guild_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    emoji: Mapped[str] = mapped_column(Text, nullable=False)
    position: Mapped[int] = mapped_column(SmallInteger, nullable=False)


class BuildVoteSession(Base, kw_only=True):
    """Link a build review to its target and recorded changes."""

    __tablename__ = "build_vote_sessions"
    __table_args__ = (
        Index("build_vote_sessions_build_idx", "build_id"),
        CheckConstraint(
            "(proposal_revision IS NULL AND proposal_patch IS NULL) OR "
            "(proposal_revision IS NOT NULL AND proposal_revision > 0 "
            "AND proposal_patch IS NOT NULL AND jsonb_typeof(proposal_patch) = 'object')",
            name="build_vote_sessions_proposal_check",
        ),
    )
    vote_session_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey(
            "vote_sessions.id",
            name="build_vote_sessions_vote_session_id_fkey",
            ondelete="CASCADE",
            onupdate="CASCADE",
        ),
        primary_key=True,
    )
    build_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey(
            "builds.id",
            name="build_vote_sessions_build_id_fkey",
            ondelete="CASCADE",
            onupdate="CASCADE",
        ),
        primary_key=True,
    )
    changes: Mapped[list[Any]] = mapped_column(JSONB, nullable=False)
    comment: Mapped[str | None] = mapped_column(Text, default=None)
    public_suggestion: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    submission_id: Mapped[UUID | None] = mapped_column(default=None)
    reviewed_revision: Mapped[int | None] = mapped_column(BigInteger, default=None)
    proposal_revision: Mapped[int | None] = mapped_column(BigInteger, default=None)
    proposal_patch: Mapped[dict[str, JSONValue] | None] = mapped_column(JSONB(none_as_null=True), default=None)


class GenericVoteSession(Base, kw_only=True):
    """Metadata for a user-created generic poll."""

    __tablename__ = "generic_vote_sessions"
    __table_args__ = (
        CheckConstraint(
            "(publication_channel_id IS NULL) = (publication_guild_id IS NULL)",
            name="generic_vote_sessions_publication_destination_check",
        ),
        Index("generic_vote_sessions_guild_idx", "guild_id"),
        CheckConstraint(
            f"visibility IN ({_VISIBILITY_VALUES})",
            name="generic_vote_sessions_visibility_check",
        ),
        CheckConstraint(f"scope IN ({_SCOPE_VALUES})", name="generic_vote_sessions_scope_check"),
        CheckConstraint(
            "scope = 'guild' OR guild_id IS NULL",
            name="generic_vote_sessions_network_guild_check",
        ),
        CheckConstraint(
            "winner_count = 1 OR (winner_count > 1 AND multiple_choice)",
            name="generic_vote_sessions_winner_count_check",
        ),
        Index("generic_vote_sessions_deadline_idx", "deadline"),
    )
    vote_session_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("vote_sessions.id", ondelete="CASCADE", onupdate="CASCADE"),
        primary_key=True,
    )
    guild_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("server_settings.server_id", ondelete="RESTRICT"), nullable=True
    )
    """The guild a server poll belongs to, whose roles weigh its ballots; network polls have none."""
    question: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", server_default=text("''"))
    """Markdown shown under the question. Empty when the author wrote none."""
    visibility: Mapped[VoteVisibility] = mapped_column(StrEnumText(VoteVisibility), nullable=False)
    scope: Mapped[PollScope] = mapped_column(
        StrEnumText(PollScope), nullable=False, server_default=PollScope.GUILD.value
    )
    """Whether publication is limited to the owning guild or spans configured vote channels."""
    multiple_choice: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    """Whether a voter may select more than one option."""
    winner_count: Mapped[int] = mapped_column(default=1, server_default=text("1"))
    """How many options win, more if the last place is tied. Only a multiple-choice poll has several."""
    announce_in_channels: Mapped[bool] = mapped_column(default=True, server_default=text("true"))
    """Whether closing the poll posts its result beside the poll's cards."""
    announcement_channel_id: Mapped[int | None] = mapped_column(BigInteger, default=None)
    """A channel in the publication guild for the result, instead of the one the poll was posted in."""
    announce_to_author: Mapped[bool] = mapped_column(default=False, server_default=text("false"))
    """Whether closing the poll sends its result to the author by direct message."""
    edited_at: Mapped[Instant | None] = mapped_column(InstantUTC(), default=None)
    """When the question or description last changed after posting. Earlier wordings are in `review_history`."""
    publication_channel_id: Mapped[int | None] = mapped_column(BigInteger, default=None)
    publication_guild_id: Mapped[int | None] = mapped_column(BigInteger, default=None)
    voting_ended_at: Mapped[Instant | None] = mapped_column(InstantUTC(), default=None)
    count_revision: Mapped[int] = mapped_column(default=0, server_default=text("0"))
    count_attempts: Mapped[int] = mapped_column(default=0, server_default=text("0"))
    retry_at: Mapped[Instant | None] = mapped_column(InstantUTC(), default=None)
    unreadable_cards: Mapped[list[int]] = mapped_column(JSONB, default_factory=list, server_default=text("'[]'"))
    review_history: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, default_factory=list, server_default=text("'[]'")
    )
    deadline: Mapped[Instant] = mapped_column(InstantUTC(), nullable=False)


class Vote(Base, kw_only=True):
    """One option on a voter's ballot and the positive weight it was cast with.

    Only polls that allow multiple choices have several rows per voter. The repository
    enforces that while it holds the session's lock.
    """

    __tablename__ = "votes"
    __table_args__ = (
        ForeignKeyConstraint(
            ["vote_session_id", "option_identifier"],
            ["vote_session_options.vote_session_id", "vote_session_options.identifier"],
            name="votes_option_fkey",
        ),
        Index("votes_account_idx", "account_id"),
        Index(
            "votes_session_account_key",
            "vote_session_id",
            "account_id",
            "option_identifier",
            unique=True,
            postgresql_where=text("account_id IS NOT NULL"),
        ),
        Index(
            "votes_session_discord_user_key",
            "vote_session_id",
            "discord_user_id",
            "option_identifier",
            unique=True,
            postgresql_where=text("discord_user_id IS NOT NULL"),
        ),
        CheckConstraint("num_nonnulls(account_id, discord_user_id) = 1", name="votes_one_voter_check"),
        CheckConstraint(
            "weight > 0 AND weight != 'Infinity'::double precision AND weight != 'NaN'::double precision",
            name="votes_weight_check",
        ),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True, init=False)
    vote_session_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey(
            "vote_sessions.id",
            name="votes_vote_session_id_fkey",
            ondelete="CASCADE",
            onupdate="CASCADE",
        ),
        nullable=False,
    )
    account_id: Mapped[int | None] = mapped_column(
        ForeignKey("accounts.id", name="votes_account_id_fkey", ondelete="CASCADE"), nullable=True, default=None
    )
    discord_user_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True, default=None)
    """The voter's Discord user ID when they voted through the bot without a consented account."""
    option_identifier: Mapped[str] = mapped_column(Text, nullable=False)
    guild_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("server_settings.server_id", name="votes_guild_id_fkey", ondelete="RESTRICT"),
        nullable=True,
        default=None,
    )
    """The guild whose card the ballot was cast on, or None for a ballot cast without Discord."""
    emoji: Mapped[str | None] = mapped_column(Text, nullable=True, default=None)
    """The alias the ballot was cast with, which a public card keeps as the voter's reaction."""
    weight: Mapped[float] = mapped_column(Float, nullable=False)
    """Positive magnitude fixed at cast; the option's choice determines the sign used in threshold scoring."""
    reasons: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, server_default=text("'{}'::text[]"), default_factory=list
    )
    """Codes of the reasons the voter gave for denying a build review."""

    vote_session: Mapped[VoteSession] = relationship(
        back_populates="votes", lazy="raise_on_sql", repr=False, init=False
    )


class VoteBallotEvent(Base, kw_only=True):
    """One change to an account's ballot, kept after the ballot itself changes again."""

    __tablename__ = "vote_ballot_events"
    __table_args__ = (
        ForeignKeyConstraint(
            ["vote_session_id", "option_identifier"],
            ["vote_session_options.vote_session_id", "vote_session_options.identifier"],
            name="vote_ballot_events_option_fkey",
            ondelete="CASCADE",
        ),
        Index("vote_ballot_events_session_idx", "vote_session_id", "id"),
        Index("vote_ballot_events_account_idx", "account_id"),
        CheckConstraint(f"change IN ({_BALLOT_CHANGE_VALUES})", name="vote_ballot_events_change_check"),
        CheckConstraint(
            "(change = 'cast') = (weight IS NOT NULL) AND (change <> 'cast' OR option_identifier IS NOT NULL)",
            name="vote_ballot_events_selection_check",
        ),
        CheckConstraint("num_nonnulls(account_id, discord_user_id) = 1", name="vote_ballot_events_one_voter_check"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True, init=False)
    vote_session_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("vote_sessions.id", name="vote_ballot_events_vote_session_id_fkey", ondelete="CASCADE"),
        nullable=False,
    )
    account_id: Mapped[int | None] = mapped_column(
        ForeignKey("accounts.id", name="vote_ballot_events_account_id_fkey", ondelete="CASCADE"), nullable=True
    )
    discord_user_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    """The voter's Discord user ID when the change came from someone without a consented account."""
    change: Mapped[BallotChange] = mapped_column(StrEnumText(BallotChange), nullable=False)
    option_identifier: Mapped[str | None] = mapped_column(Text, nullable=True)
    """The option cast, or the one taken off a ballot that keeps others. None when the whole ballot was removed."""
    weight: Mapped[float | None] = mapped_column(Float, nullable=True)
    guild_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    """The guild whose card the change came from, or None for a change made without Discord."""
    emoji: Mapped[str | None] = mapped_column(Text, nullable=True)
    recorded_at: Mapped[Instant] = mapped_column(
        InstantUTC(), nullable=False, server_default=func.now(), default_factory=Instant.now
    )


class GuildVoteEmoji(Base, kw_only=True):
    """One ordered emoji in a guild/session-kind preset."""

    __tablename__ = "guild_vote_emojis"
    __table_args__ = (
        UniqueConstraint("guild_id", "kind", "position", name="guild_vote_emojis_position_key"),
        CheckConstraint(f"kind IN ({_KIND_VALUES})", name="guild_vote_emojis_kind_check"),
        CheckConstraint(f"choice IN ({_CHOICE_VALUES})", name="guild_vote_emojis_choice_check"),
    )
    guild_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("server_settings.server_id", ondelete="CASCADE"), primary_key=True
    )
    kind: Mapped[VoteKind] = mapped_column(StrEnumText(VoteKind), primary_key=True)
    identifier: Mapped[str] = mapped_column(Text, nullable=False)
    emoji: Mapped[str] = mapped_column(Text, primary_key=True)
    choice: Mapped[VoteChoice] = mapped_column(StrEnumText(VoteChoice), nullable=False)
    label: Mapped[str | None] = mapped_column(Text, nullable=True, default=None)
    position: Mapped[int] = mapped_column(SmallInteger, nullable=False)


class GenericVoteRoleWeight(Base, kw_only=True):
    """A role multiplier one server poll was created with."""

    __tablename__ = "generic_vote_role_weights"
    __table_args__ = (
        CheckConstraint(
            "multiplier > 0 AND multiplier != 'Infinity'::double precision AND multiplier != 'NaN'::double precision",
            name="generic_vote_role_weights_multiplier_check",
        ),
    )
    vote_session_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("generic_vote_sessions.vote_session_id", ondelete="CASCADE"), primary_key=True
    )
    role_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    multiplier: Mapped[float] = mapped_column(Float, nullable=False)


class GuildVoteRoleWeight(Base, kw_only=True):
    """A role multiplier scoped to one guild and session kind. New server polls start from the generic ones."""

    __tablename__ = "guild_vote_role_weights"
    __table_args__ = (
        CheckConstraint(f"kind IN ({_KIND_VALUES})", name="guild_vote_role_weights_kind_check"),
        CheckConstraint(
            "multiplier > 0 AND multiplier != 'Infinity'::double precision AND multiplier != 'NaN'::double precision",
            name="guild_vote_role_weights_multiplier_check",
        ),
    )
    guild_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("server_settings.server_id", ondelete="CASCADE"), primary_key=True
    )
    kind: Mapped[VoteKind] = mapped_column(StrEnumText(VoteKind), primary_key=True)
    role_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    multiplier: Mapped[float] = mapped_column(Float, nullable=False)


class PollSchedule(Base, kw_only=True):
    """Private poll drafts awaiting publication."""

    __tablename__ = "poll_schedules"
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True, init=False)
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"))
    discord_id: Mapped[int] = mapped_column(BigInteger)
    guild_id: Mapped[int] = mapped_column(BigInteger, index=True)
    channel_id: Mapped[int] = mapped_column(BigInteger)
    starts: Mapped[Instant] = mapped_column(InstantUTC)
    next_attempt: Mapped[Instant | None] = mapped_column(InstantUTC, index=True)
    failures: Mapped[int] = mapped_column(default=0)
    settings: Mapped[dict[str, Any]] = mapped_column(JSONB)
