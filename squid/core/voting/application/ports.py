"""Voting application ports."""

from collections.abc import Collection, Mapping, Sequence
from typing import Literal, Protocol

from whenever import Instant

from squid.core.pagination import Page, PageSelector
from squid.core.permissions.application.ports import PermissionUnitOfWork
from squid.core.voting.domain import (
    DEFAULT_ANNOUNCEMENT,
    BallotChange,
    EmojiPreset,
    GuildMember,
    PollScope,
    ResultAnnouncement,
    ReviewFilters,
    ReviewSort,
    RoleWeight,
    StoredVoteMutation,
    Thresholds,
    VoteChange,
    VoteKind,
    VoteMenu,
    VoteOption,
    Voter,
    VoteRejection,
    VoteSessionSnapshot,
    VoteStatus,
    VoteVisibility,
)
from squid.core.voting.domain.models import VoteConfiguration
from squid.core.voting.schedules import ScheduledPoll


class VoterGuildMembers(Protocol):
    """Look up what a guild says about a voter who is acting somewhere else."""

    async def voter_member(
        self, guild_id: int, voter: Voter, *, fresh: bool = False
    ) -> GuildMember | Literal[VoteRejection.BANNED] | None:
        """Return the voter's member, `BANNED` if the guild bans them, or None if they are neither.

        An account is banned when any of its Discord identities is. A guild whose members or
        bans the bot may not read counts as neither. `fresh` ignores a recent answer.

        Raises:
            DiscordMemberServiceUnavailableError: If Discord cannot answer now.
        """
        ...


class VoteRepository(Protocol):
    """Storage operations used by VoteService to manage voting sessions.

    A voting session represents one build review or poll. Several
    Discord messages can display the same voting session; they share its ballots
    and result. A ballot records what one voter selected and the weight it was cast with,
    and every change to a ballot is also kept as a ballot event.

    Changes to one voting session must run one at a time. Updating ballots and
    checking whether their net score closes the vote belong to the same transaction,
    so a concurrent request cannot decide against a partly updated score.

    VoteService determines voter eligibility and ballot weights. Repository methods
    store the supplied changes; the surrounding VoteUnitOfWork commits them.
    """

    async def schedule_poll(self, draft: ScheduledPoll) -> int: ...

    async def scheduled_polls(
        self, *, guild_id: int | None = None, schedule_id: int | None = None, due: Instant | None = None
    ) -> Sequence[ScheduledPoll]: ...

    async def remove_schedule(self, schedule_id: int) -> bool: ...

    async def retry_schedule(self, draft: ScheduledPoll, when: Instant | None) -> bool: ...

    async def get_or_create_build_submission_session(
        self,
        *,
        author_account_id: int,
        thresholds: Thresholds,
        staff_review_at: Instant,
        build_id: int,
        changes: Sequence[VoteChange],
        menu: VoteMenu,
    ) -> int: ...

    async def create_generic_session(
        self,
        *,
        author_account_id: int,
        question: str,
        visibility: VoteVisibility,
        deadline: Instant,
        menu: VoteMenu,
        guild_id: int | None = None,
        scope: PollScope = PollScope.GUILD,
        publication_channel_id: int | None = None,
        publication_guild_id: int | None = None,
        role_weights: Sequence[RoleWeight] = (),
        multiple_choice: bool = False,
        winner_count: int = 1,
        announcement: ResultAnnouncement = DEFAULT_ANNOUNCEMENT,
        description: str = "",
    ) -> int: ...

    async def attach_message(self, vote_session_id: int, message_id: int) -> None:
        """Attach an already recorded presentation message, tolerating an exact replay."""
        ...

    async def open_session_id_for_message(self, message_id: int) -> int | None: ...

    async def get_by_message(self, message_id: int) -> VoteSessionSnapshot | None:
        """Return the session a live Discord card displays."""
        ...

    async def get(self, vote_session_id: int) -> VoteSessionSnapshot | None: ...

    async def list_open(self, kind: VoteKind) -> Sequence[VoteSessionSnapshot]: ...

    async def list_reviews(
        self, filters: ReviewFilters, *, sort: ReviewSort, selector: PageSelector, page_size: int
    ) -> Page[VoteSessionSnapshot]:
        """Read one page of build review sessions in display order."""
        ...

    async def list_network_polls(
        self, statuses: Collection[VoteStatus], *, selector: PageSelector, page_size: int
    ) -> Page[VoteSessionSnapshot]: ...

    async def cast_vote(
        self,
        vote_session_id: int,
        voter: Voter,
        option: VoteOption,
        weight: float,
        *,
        guild_id: int | None = None,
        emoji: str | None = None,
        toggle: bool = True,
        count_revision: int | None = None,
    ) -> StoredVoteMutation | None:
        """Toggle a selected option off, or select it, then check thresholds.

        A newly selected option replaces the previous one, or joins it in a multiple-choice
        poll. `guild_id` and `emoji` record the card and alias used, if any. Return None if
        the session is missing or closed. With `toggle` false, selecting the stored
        option again keeps it.
        """
        ...

    async def choose(
        self,
        vote_session_id: int,
        voter: Voter,
        options: Sequence[VoteOption],
        weight: float,
        *,
        guild_id: int | None = None,
        emojis: Mapping[str, str] = {},
    ) -> StoredVoteMutation | None:
        """Replace a ballot with exactly these options; None if the session is missing or closed.

        `weight` is the voter's own, before each option's multiplier.
        """
        ...

    async def clear_vote(
        self, vote_session_id: int, voter: Voter, *, change: BallotChange = BallotChange.CLEAR
    ) -> StoredVoteMutation | None:
        """Remove a ballot, recording `change`, and check thresholds; None if the session is missing or closed."""
        ...

    async def give_reasons(
        self, vote_session_id: int, voter: Voter, reasons: Sequence[str]
    ) -> StoredVoteMutation | None:
        """Replace the reasons on a voter's deny ballot, if they have one; None if the session is missing or closed."""
        ...

    async def close(self, vote_session_id: int) -> StoredVoteMutation | None:
        """Close an open session as cancelled; return None if it is missing or already closed."""
        ...

    async def transition_poll(
        self,
        snapshot: VoteSessionSnapshot,
        status: VoteStatus,
        *,
        retry_at: Instant | None = None,
        unreadable: Sequence[int] = (),
        deadline: Instant | None = None,
        question: str | None = None,
        description: str | None = None,
        actor_id: int | None = None,
        reason: str = "",
        claim: bool = False,
    ) -> VoteSessionSnapshot | None: ...

    async def guild_polls(self, guild_id: int, *, ended_since: Instant, limit: int) -> Sequence[VoteSessionSnapshot]:
        """List polls with a card in the guild: open ones by deadline, then ended ones, latest first."""
        ...

    async def pending_reviews(self, guild_id: int) -> Sequence[VoteSessionSnapshot]: ...

    async def list_due(self, now: Instant) -> Sequence[VoteSessionSnapshot]: ...

    async def list_build_maintainers(self, build_id: int) -> frozenset[int]:
        """Return the build's submitter and the accounts linked to its creator credits."""
        ...

    async def lock_configuration(self, guild_id: int) -> None: ...

    async def configurations(self, guild_id: int) -> dict[VoteKind, VoteConfiguration]: ...

    async def get_emoji_presets(self, guild_ids: Sequence[int], kind: VoteKind) -> dict[int, EmojiPreset]: ...

    async def get_emoji_preset(self, guild_id: int, kind: VoteKind) -> EmojiPreset | None: ...

    async def set_emoji_preset(self, preset: EmojiPreset) -> None: ...

    async def list_role_weights(self, guild_id: int, kind: VoteKind) -> Sequence[RoleWeight]: ...

    async def set_role_weight(self, weight: RoleWeight) -> None: ...

    async def reset_configuration(self, guild_id: int, kind: VoteKind | None = None) -> None: ...


class VoteUnitOfWork(PermissionUnitOfWork, Protocol):
    @property
    def votes(self) -> VoteRepository: ...
