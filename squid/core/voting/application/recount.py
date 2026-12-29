"""Rebuild stored ballots from the reactions on a voting session's cards.

People vote by reacting to a session's cards (its Discord messages), and the bot stores each
reaction as a ballot as the event arrives. A reaction added while the bot was offline is never
delivered, so the stored ballots can fall behind the cards. A recount reads the reactions that
are actually on the cards and casts the ballots they imply.

Reading every reacting user is one Discord request per hundred users per option per card, so
ordinary recounts run on request. Final counts report unreadable cards so the caller
can retry or request staff review before publishing a result.

The recount never withdraws a ballot. A missing reaction does not show that the voter changed
their mind: the card may be unreachable, the reactions may have been cleared, or an anonymous
vote may have removed the reaction on purpose after storing the ballot.
"""

import logging
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Protocol

from squid.core.actors import UserActor
from squid.core.permissions.errors import DiscordMemberServiceUnavailableError
from squid.core.voting.application.services import VoteService
from squid.core.voting.domain import GuildMember, VoteMessage, Voter, VoteRejection, VoteSessionSnapshot


@dataclass(frozen=True, slots=True)
class CardReactions:
    """The vote reactions on one card, as Discord currently reports them."""

    voters: Mapping[str, Sequence[int]]
    """Discord IDs of the people reacting with each requested emoji, in no particular order.

    Bots, including this one, are left out. An emoji nobody reacted with may be missing.
    """
    own: frozenset[str] = field(default_factory=frozenset)
    """The requested emojis this bot has reacted with, which voters click to vote."""


class VoteCardReactions(Protocol):
    """Read and change the reactions on vote cards through Discord.

    The bot implements this with its gateway client and the worker with Discord's REST API.
    Emojis are written the way a stored vote option writes them: a Unicode emoji, or
    `<:name:id>` for a custom one.
    """

    async def read(self, card: VoteMessage, emojis: Sequence[str]) -> CardReactions | None:
        """Return the card's reactions for these emojis, or None if the card cannot be read."""
        ...

    async def remove(self, card: VoteMessage, emoji: str, user_id: int) -> None:
        """Remove one person's reaction, ignoring a card or reaction that is already gone."""
        ...

    async def add_own(self, card: VoteMessage, emoji: str) -> None:
        """React with an option's emoji as the bot, ignoring a card that is gone or locked."""
        ...


class ReactingMembers(Protocol):
    """Look up the roles a reacting Discord user holds in a card's guild."""

    async def member(self, guild_id: int, discord_user_id: int) -> GuildMember | None:
        """Return the member, or None when they are confirmed absent.

        Raises:
            DiscordMemberServiceUnavailableError: If Discord cannot answer now.
        """
        ...


class ConsentedVoterLookup(Protocol):
    """Find the account a reacting Discord user may vote with."""

    async def account_ids_for_discord_users(self, user_ids: Collection[int]) -> dict[int, int]:
        """Return known accounts by Discord ID without creating accounts for unlinked users."""
        ...


@dataclass(frozen=True, slots=True)
class _ObservedReaction:
    card: VoteMessage
    user_id: int
    emoji: str
    option_id: str


@dataclass(frozen=True, slots=True)
class _Ballot:
    """What a recount did with one voter's reactions."""

    option_id: str | None
    """The option these reactions leave on the voter's stored ballot, if any."""
    changed: bool = False
    retry_cards: tuple[int, ...] = ()
    """Cards whose observed reactions still require a successful membership lookup."""
    unresolved: bool = False
    """True when the ballot could not be judged, so its reactions must be left in place."""


class BallotRecounter:
    """Cast the ballots implied by the reactions on an open session's cards.

    Callers in the same process must not run a recount and a live reaction for the same
    session at once: both read the stored ballots and then change them. The bot serializes
    them with one lock per session. The worker only recounts a session right before it
    closes it, and casts use select semantics (`toggle=False`), so a live reaction that lands
    in the bot meanwhile cannot be withdrawn by the recount.
    """

    def __init__(
        self, votes: VoteService, cards: VoteCardReactions, voters: ConsentedVoterLookup, members: ReactingMembers
    ) -> None:
        self._votes = votes
        self._cards = cards
        self._voters = voters
        self._members = members

    async def count_cards(
        self, vote_session_id: int, count_revision: int | None = None
    ) -> tuple[bool, tuple[int, ...]]:
        """Make the session's ballots and card reactions agree, as far as Discord allows.

        For each voter seen reacting:

        - If one of its reactions is for its stored option, the ballot stays.
        - One distinct option becomes its ballot. Conflicting options preserve the stored
          ballot, or remain unresolved when the voter has no stored ballot.
        - In a multiple-choice poll, every option seen joins the ballot.
        - Reactions for any other option are removed from public polls, and every reaction
          is removed from anonymous votes, whose cards must not show who voted.

        People without an account vote under their Discord ID. Voters with no
        reactions keep their stored ballots. Finally the bot adds back any
        option reaction of its own that is missing, so people can still vote.

        Returns:
            Whether any ballot changed, and the cards whose reactions could not be read or
            whose voters could not be checked. Sessions that are closed, unknown or voted
            on with buttons are left alone.
        """
        snapshot = await self._votes.get_session(vote_session_id)
        if snapshot is None or not snapshot.uses_reactions:
            return False, ()
        can_recount = snapshot.is_open if count_revision is None else snapshot.is_counting(count_revision)
        if not can_recount:
            return False, ()
        unreadable: set[int] = set()

        # Read every reachable card.
        cards: list[tuple[VoteMessage, tuple[str, ...], CardReactions]] = []
        observations: list[_ObservedReaction] = []
        for card in snapshot.messages:
            aliases = snapshot.menu.aliases_for_guild(card.guild_id)
            emojis = tuple(alias.emoji for alias in aliases)
            try:
                reactions = await self._cards.read(card, emojis)
            except Exception:
                if count_revision is None:
                    raise
                logging.getLogger(__name__).exception("Could not read vote card %s", card.id)
                reactions = None
            if reactions is None:
                unreadable.add(card.id)
                continue
            cards.append((card, emojis, reactions))
            for alias in aliases:
                observations.extend(
                    _ObservedReaction(card, user_id, alias.emoji, alias.option_id)
                    for user_id in reactions.voters.get(alias.emoji, ())
                )

        accounts = await self._voters.account_ids_for_discord_users({reaction.user_id for reaction in observations})
        # Multiple choices cannot conflict, so each option is settled on its own.
        observed: dict[tuple[Voter, str | None], list[_ObservedReaction]] = {}
        for reaction in observations:
            account_id = accounts.get(reaction.user_id)
            voter = Voter.discord(reaction.user_id) if account_id is None else Voter.account(account_id)
            observed.setdefault((voter, reaction.option_id if snapshot.multiple_choice else None), []).append(reaction)

        # Cast one ballot per voter and tidy its reactions.
        changed = False
        for (voter, _), reactions_for_voter in observed.items():
            ballot = await self._apply(snapshot, voter, reactions_for_voter, count_revision)
            changed = changed or ballot.changed
            unreadable.update(ballot.retry_cards)
            if ballot.unresolved:
                continue
            for reaction in reactions_for_voter:
                if snapshot.is_anonymous or reaction.option_id != ballot.option_id:
                    await self._cards.remove(reaction.card, reaction.emoji, reaction.user_id)

        # Put back the option reactions voters click.
        for card, emojis, reactions in cards:
            for emoji in emojis:
                if emoji not in reactions.own:
                    await self._cards.add_own(card, emoji)
        return changed, tuple(sorted(unreadable))

    async def _apply(
        self,
        snapshot: VoteSessionSnapshot,
        voter: Voter,
        reactions: Sequence[_ObservedReaction],
        count_revision: int | None,
    ) -> _Ballot:
        """Cast the ballot these reactions imply, unless the stored one already matches."""
        held = [selection.option_id for selection in snapshot.selections_for(voter)]
        if (
            kept := next((reaction.option_id for reaction in reactions if reaction.option_id in held), None)
        ) is not None:
            return _Ballot(kept)
        stored = held[0] if held and not snapshot.multiple_choice else None
        if len({reaction.option_id for reaction in reactions}) > 1:
            return _Ballot(stored, unresolved=stored is None)
        # Mirrored cards can show the same choice in several guilds or under
        # different Discord identities linked to one account. Any eligible
        # observation establishes the ballot. Read each membership only once.
        examined: set[tuple[int, int]] = set()
        retry: list[int] = []
        rejected = False
        for reaction in reactions:
            guild_id, user_id = reaction.card.guild_id, reaction.user_id
            if (guild_id, user_id) in examined:
                continue
            examined.add((guild_id, user_id))
            try:
                member = await self._members.member(guild_id, user_id)
                if member is None:
                    continue
                actor = UserActor(
                    account_id=voter.account_id,
                    discord_user_id=user_id,
                    guild_id=guild_id,
                    discord_role_ids=member.role_ids,
                    discord_guild_admin=member.manage_server,
                )
                # A build review's voter is also looked up in the guild that weighs it.
                result = await self._votes._record_observed_reaction(
                    actor, snapshot.id, reaction.option_id, emoji=reaction.emoji, count_revision=count_revision
                )
            except DiscordMemberServiceUnavailableError:
                logging.getLogger(__name__).warning("Could not read a reacting voter's roles", exc_info=True)
                retry.append(reaction.card.id)
                continue
            if result.rejection is VoteRejection.CLOSED:
                return _Ballot(stored, unresolved=True)
            if result.accepted:
                return _Ballot(reaction.option_id, changed=True)
            rejected = True
        return _Ballot(stored, unresolved=bool(retry) or not rejected, retry_cards=tuple(retry))
