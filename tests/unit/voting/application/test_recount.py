"""Rebuilding ballots from the reactions on a session's cards."""

from collections.abc import Collection, Sequence
from dataclasses import dataclass, field, replace
from typing import override

import pytest

from squid.core.actors import Actor
from squid.core.permissions.errors import DiscordMemberServiceUnavailableError
from squid.core.voting.application import VoteService
from squid.core.voting.application.recount import BallotRecounter, CardReactions
from squid.core.voting.domain import (
    CastVoteResult,
    GuildMember,
    PollScope,
    VoteMessage,
    Voter,
    VoteRejection,
    VoteSelection,
    VoteSessionSnapshot,
    VoteVisibility,
)
from tests.support.voting import build_snapshot, generic_menu, poll_snapshot

CARD = VoteMessage(100, 200, 10)


@dataclass
class Votes(VoteService):
    """Record casts; the stored snapshot does not change, as each account is judged once."""

    snapshot: VoteSessionSnapshot
    rejection: VoteRejection | None = None
    casts: list[tuple[Voter, str, str | None, bool]] = field(default_factory=list)

    @override
    async def get_session(self, vote_session_id: int) -> VoteSessionSnapshot | None:
        return self.snapshot if vote_session_id == self.snapshot.id else None

    @override
    async def _record_observed_reaction(
        self, voter: Actor, vote_session_id: int, option_id: str, *, emoji: str, count_revision: int | None = None
    ) -> CastVoteResult:
        self.casts.append((Voter.of(voter.require_user()), option_id, emoji, False))
        return CastVoteResult(self.snapshot, self.rejection)


@dataclass
class Cards:
    reactions: dict[int, CardReactions]
    removed: list[tuple[str, int]] = field(default_factory=list)
    added: list[str] = field(default_factory=list)

    async def read(self, card: VoteMessage, emojis: Sequence[str]) -> CardReactions | None:
        return self.reactions.get(card.id)

    async def remove(self, card: VoteMessage, emoji: str, user_id: int) -> None:
        self.removed.append((emoji, user_id))

    async def add_own(self, card: VoteMessage, emoji: str) -> None:
        self.added.append(emoji)


class Voters:
    """Discord user N votes as account N + 1000; user 99 has no consented account."""

    def __init__(self) -> None:
        self.lookups: list[tuple[int, ...]] = []

    async def account_ids_for_discord_users(self, user_ids: Collection[int]) -> dict[int, int]:
        self.lookups.append(tuple(sorted(user_ids)))
        return {user_id: user_id + 1000 for user_id in user_ids if user_id != 99}


def _snapshot(*, selections: tuple[VoteSelection, ...] = ()) -> VoteSessionSnapshot:
    return poll_snapshot(visibility=VoteVisibility.VISIBLE_LIVE, messages=(CARD,), selections=selections)


_REVIEW = build_snapshot(id=1, messages=(CARD,))
"""An anonymous vote taken by reaction, unlike anonymous polls."""


class Members:
    """Every reacting user is a member without roles, except those listed as unreadable."""

    def __init__(self, unreadable: frozenset[int] = frozenset()) -> None:
        self.unreadable = unreadable

    async def member(self, guild_id: int, discord_user_id: int) -> GuildMember | None:
        if discord_user_id in self.unreadable:
            raise DiscordMemberServiceUnavailableError
        return GuildMember(discord_user_id)


def _recounter(votes: Votes, cards: Cards, members: Members | None = None) -> BallotRecounter:
    return BallotRecounter(votes, cards, Voters(), members or Members())


async def test_a_reaction_missed_while_offline_becomes_a_ballot() -> None:
    votes = Votes(_snapshot())
    cards = Cards({100: CardReactions({"2️⃣": [1]}, own=frozenset({"1️⃣", "2️⃣"}))})

    assert (await _recounter(votes, cards).count_cards(1))[0]

    # Select, not toggle, so repeating the recount cannot withdraw the ballot.
    assert votes.casts == [(Voter.account(1001), "two", "2️⃣", False)]
    assert (cards.removed, cards.added) == ([], [])


async def test_conflicting_choices_without_a_ballot_remain_for_the_voter_to_resolve() -> None:
    votes = Votes(_snapshot())
    cards = Cards({100: CardReactions({"1️⃣": [1], "2️⃣": [1]})})

    assert not (await _recounter(votes, cards).count_cards(1))[0]
    assert votes.casts == []
    assert cards.removed == []


async def test_a_multiple_choice_recount_adds_the_choices_a_ballot_lacks() -> None:
    poll = poll_snapshot(
        visibility=VoteVisibility.VISIBLE_LIVE,
        messages=(CARD,),
        multiple_choice=True,
        selections=(VoteSelection(Voter.account(1001), 10, "one", "1️⃣", 1),),
    )
    votes = Votes(poll)
    cards = Cards({100: CardReactions({"1️⃣": [1], "2️⃣": [1]})})

    assert (await _recounter(votes, cards).count_cards(1))[0]
    assert votes.casts == [(Voter.account(1001), "two", "2️⃣", False)]
    assert cards.removed == []


async def test_anonymous_reactions_are_removed_after_casting_even_without_an_account() -> None:
    votes = Votes(_REVIEW)
    cards = Cards({100: CardReactions({"👍": [1, 99]}, own=frozenset({"👍", "👎"}))})

    await _recounter(votes, cards).count_cards(1)

    assert votes.casts == [(Voter.account(1001), "approve", "👍", False), (Voter.discord(99), "approve", "👍", False)]
    assert sorted(cards.removed) == [("👍", 1), ("👍", 99)]


_NETWORK_POLL = poll_snapshot(
    guild_id=None,
    scope=PollScope.NETWORK,
    visibility=VoteVisibility.VISIBLE_LIVE,
    messages=(CARD,),
    menu=generic_menu(None),
)


@pytest.mark.parametrize(("snapshot", "emoji"), [(_REVIEW, "👍"), (_NETWORK_POLL, "1️⃣")])
async def test_a_voter_whose_roles_cannot_be_read_keeps_their_reactions(
    snapshot: VoteSessionSnapshot, emoji: str
) -> None:
    """The reacting member's roles decide their vote, so an unreadable member stays uncounted."""
    votes = Votes(snapshot)
    cards = Cards({100: CardReactions({emoji: [1]})})

    assert not (await _recounter(votes, cards, Members(frozenset({1}))).count_cards(1))[0]

    assert (votes.casts, cards.removed) == ([], [])


async def test_unreadable_cards_are_skipped_and_missing_option_reactions_restored() -> None:
    second = VoteMessage(101, 201, 10)
    votes = Votes(replace(_snapshot(), messages=(CARD, second)))
    cards = Cards({101: CardReactions({}, own=frozenset({"2️⃣"}))})

    assert not (await _recounter(votes, cards).count_cards(1))[0]

    assert cards.added == ["1️⃣"]
