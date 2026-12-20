"""Voting application ports."""

from collections.abc import Sequence
from typing import Protocol

from whenever import Instant

from squid.core.actors import UserActor
from squid.core.pagination import Page, PageSelector
from squid.core.permissions.application.ports import PermissionUnitOfWork
from squid.core.voting.domain import (
    BallotChange,
    EmojiPreset,
    GuildMember,
    PollScope,
    ReviewFilters,
    ReviewSort,
    RoleWeight,
    StoredVoteMutation,
    VoteChange,
    VoteKind,
    VoteMenu,
    VoteOption,
    Voter,
    VoteSessionSnapshot,
    VoteStatus,
    VoteVisibility,
)
from squid.core.voting.domain.models import VoteConfiguration


class VoteWeightPolicy(Protocol):
    """Calculate a positive base weight, or return None for an ineligible actor.

    VoteService applies the selected option's multiplier to this weight.
    """

    async def calculate(self, actor: UserActor, session: VoteSessionSnapshot) -> float | None: ...


class VoteRepository(Protocol):
    """Storage operations used by VoteService to manage voting sessions.

    A voting session represents one build review, deletion vote, or poll. Several
    Discord messages can display the same voting session; they share its ballots
    and result. A ballot records one voter's selected option and the weight it was cast with,
    and every change to a ballot is also kept as a ballot event.

    Changes to one voting session must run one at a time. Updating ballots and
    checking whether their net score closes the vote belong to the same transaction,
    so a concurrent request cannot decide against a partly updated score.

    VoteService determines voter eligibility and ballot weights. Repository methods
    store the supplied changes; the surrounding VoteUnitOfWork commits them.
    """

    async def get_or_create_build_submission_session(
        self,
        *,
        author_account_id: int,
        pass_threshold: int,
        fail_threshold: int,
        build_id: int,
        changes: Sequence[VoteChange],
        menu: VoteMenu,
    ) -> int: ...

    async def create_build_session(
        self,
        *,
        author_account_id: int,
        pass_threshold: int,
        fail_threshold: int,
        build_id: int,
        changes: Sequence[VoteChange],
        menu: VoteMenu,
    ) -> int: ...

    async def create_delete_log_session(
        self,
        *,
        author_account_id: int,
        pass_threshold: int,
        fail_threshold: int,
        message_id: int,
        channel_id: int,
        server_id: int,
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
        """Toggle the same option off or replace the ballot, then check thresholds.

        `guild_id` and `emoji` record the card and alias used, if any. Return None if
        the session is missing or closed. With `toggle` false, selecting the stored
        option again keeps the ballot instead of removing it.
        """
        ...

    async def clear_vote(
        self, vote_session_id: int, voter: Voter, *, change: BallotChange = BallotChange.CLEAR
    ) -> StoredVoteMutation | None:
        """Remove a ballot, recording `change`, and check thresholds; None if the session is missing or closed."""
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
        actor_id: int | None = None,
        reason: str = "",
        claim: bool = False,
    ) -> VoteSessionSnapshot | None: ...

    async def pending_reviews(self, guild_id: int) -> Sequence[int]: ...

    async def list_due(self, now: Instant) -> Sequence[VoteSessionSnapshot]: ...

    async def get_member(self, guild_id: int, account_id: int) -> GuildMember | None:
        """Return the account's stored membership in a guild, or None if none is stored."""
        ...

    async def list_build_maintainers(self, build_id: int) -> frozenset[int]:
        """Return the build's submitter and the accounts linked to its creator credits."""
        ...

    async def record_members(self, guild_id: int, members: Sequence[GuildMember], *, complete: bool) -> None:
        """Store memberships of existing accounts; with `complete`, forget the guild's other members."""
        ...

    async def forget_member(self, guild_id: int, discord_user_id: int) -> None: ...

    async def lock_configuration(self, guild_id: int) -> None: ...

    async def configurations(self, guild_id: int) -> dict[VoteKind, VoteConfiguration]: ...

    async def get_emoji_presets(self, guild_ids: Sequence[int], kind: VoteKind) -> dict[int, EmojiPreset]: ...

    async def get_emoji_preset(self, guild_id: int, kind: VoteKind) -> EmojiPreset | None: ...

    async def set_emoji_preset(self, preset: EmojiPreset) -> None: ...

    async def list_role_weights(self, guild_id: int, kind: VoteKind) -> Sequence[RoleWeight]: ...

    async def set_role_weight(self, weight: RoleWeight) -> None: ...

    async def remove_role_weight(self, guild_id: int, kind: VoteKind, role_id: int) -> None: ...

    async def reset_configuration(self, guild_id: int, kind: VoteKind | None = None) -> None: ...


class VoteUnitOfWork(PermissionUnitOfWork, Protocol):
    @property
    def votes(self) -> VoteRepository: ...
