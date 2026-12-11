"""Rebuilding ballots from the reactions on a session's cards."""

from collections.abc import Collection, Sequence
from dataclasses import dataclass, field, replace
from typing import override

import pytest

from squid.core.actors import Actor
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
    VoteStatus,
    VoteVisibility,
)
from tests.support.voting import generic_menu, poll_snapshot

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


def _snapshot(*, anonymous: bool = False, selections: tuple[VoteSelection, ...] = ()) -> VoteSessionSnapshot:
    visibility = VoteVisibility.ANONYMOUS_LIVE if anonymous else VoteVisibility.VISIBLE_LIVE
    return poll_snapshot(visibility=visibility, messages=(CARD,), selections=selections)


class Members:
    """Every reacting user is a member without roles, except those listed as unreadable."""

    def __init__(self, unreadable: frozenset[int] = frozenset()) -> None:
        self.unreadable = unreadable

    async def member(self, guild_id: int, discord_user_id: int) -> GuildMember | None:
        if discord_user_id in self.unreadable:
            raise TimeoutError
        return GuildMember(discord_user_id)


def _recounter(votes: Votes, cards: Cards, members: Members | None = None) -> BallotRecounter:
    return BallotRecounter(votes, cards, Voters(), members or Members())


async def test_a_reaction_missed_while_offline_becomes_a_ballot() -> None:
    votes = Votes(_snapshot())
    cards = Cards({100: CardReactions({"2️⃣": [1]}, own=frozenset({"1️⃣", "2️⃣"}))})

    assert await _recounter(votes, cards).recount(1)

    # Select, not toggle, so repeating the recount cannot withdraw the ballot.
    assert votes.casts == [(Voter.account(1001), "two", "2️⃣", False)]
    assert (cards.removed, cards.added) == ([], [])


async def test_a_reaction_for_the_stored_option_wins_and_the_others_are_removed() -> None:
    stored = VoteSelection(Voter.account(1001), 10, "two", "2️⃣", 1)
    votes = Votes(_snapshot(selections=(stored,)))
    cards = Cards({100: CardReactions({"1️⃣": [1], "2️⃣": [1]}, own=frozenset({"1️⃣", "2️⃣"}))})

    assert not await _recounter(votes, cards).recount(1)

    assert votes.casts == []
    assert cards.removed == [("1️⃣", 1)]


async def test_conflicting_choices_without_a_ballot_remain_for_the_voter_to_resolve() -> None:
    votes = Votes(_snapshot())
    cards = Cards({100: CardReactions({"1️⃣": [1], "2️⃣": [1]})})

    assert not await _recounter(votes, cards).recount(1)
    assert votes.casts == []
    assert cards.removed == []


async def test_anonymous_reactions_are_removed_after_casting_even_without_an_account() -> None:
    votes = Votes(_snapshot(anonymous=True))
    cards = Cards({100: CardReactions({"1️⃣": [1, 99]}, own=frozenset({"1️⃣", "2️⃣"}))})

    await _recounter(votes, cards).recount(1)

    assert votes.casts == [(Voter.account(1001), "one", "1️⃣", False), (Voter.discord(99), "one", "1️⃣", False)]
    assert sorted(cards.removed) == [("1️⃣", 1), ("1️⃣", 99)]


async def test_a_voter_whose_roles_cannot_be_read_keeps_their_reactions() -> None:
    """A server poll is weighed by the reacting member's roles, so an unreadable member stays uncounted."""
    votes = Votes(_snapshot(anonymous=True))
    cards = Cards({100: CardReactions({"1️⃣": [1]}, own=frozenset({"1️⃣", "2️⃣"}))})

    assert not await _recounter(votes, cards, Members(frozenset({1}))).recount(1)

    assert (votes.casts, cards.removed) == ([], [])


async def test_a_refused_ballot_keeps_only_the_reaction_for_the_stored_option() -> None:
    stored = VoteSelection(Voter.account(1001), 10, "one", "1️⃣", 1)
    votes = Votes(_snapshot(selections=(stored,)), rejection=VoteRejection.NOT_ELIGIBLE)
    cards = Cards({100: CardReactions({"2️⃣": [1, 2]}, own=frozenset({"1️⃣", "2️⃣"}))})

    assert not await _recounter(votes, cards).recount(1)

    assert [cast[:2] for cast in votes.casts] == [(Voter.account(1001), "two"), (Voter.account(1002), "two")]
    assert sorted(cards.removed) == [("2️⃣", 1), ("2️⃣", 2)]


async def test_unreadable_cards_are_skipped_and_missing_option_reactions_restored() -> None:
    second = VoteMessage(101, 201, 10)
    votes = Votes(replace(_snapshot(), messages=(CARD, second)))
    cards = Cards({101: CardReactions({}, own=frozenset({"2️⃣"}))})

    assert not await _recounter(votes, cards).recount(1)

    assert cards.added == ["1️⃣"]


@pytest.mark.parametrize("status", [VoteStatus.CLOSED, None])
async def test_closed_or_unknown_sessions_are_left_alone(status: VoteStatus | None) -> None:
    snapshot = _snapshot() if status is None else replace(_snapshot(), status=status)
    votes = Votes(snapshot)
    cards = Cards({100: CardReactions({"1️⃣": [1]})})

    assert not await _recounter(votes, cards).recount(2 if status is None else 1)

    assert (votes.casts, cards.removed, cards.added) == ([], [], [])


async def test_mirrored_cards_resolve_each_discord_identity_once_and_preserve_ambiguous_choices() -> None:
    second = VoteMessage(101, 201, 10)
    votes = Votes(poll_snapshot(status=VoteStatus.COUNTING, messages=(CARD, second)))
    cards = Cards({100: CardReactions({"1️⃣": [1, 99]}), 101: CardReactions({"1️⃣": [1], "2️⃣": [99]})})
    voters = Voters()
    assert votes.snapshot.poll is not None
    changed, unreadable = await BallotRecounter(votes, cards, voters, Members()).count_cards(
        votes.snapshot.id, votes.snapshot.poll.count_revision
    )
    assert changed
    assert unreadable == ()
    assert voters.lookups == [(1, 99)]
    assert votes.casts == [(Voter.account(1001), "one", "1️⃣", False)]
    assert all(user_id != 99 for _, user_id in cards.removed)


@pytest.mark.parametrize("lookup_failed", [False, True])
async def test_another_guild_can_establish_the_same_network_poll_ballot(lookup_failed: bool) -> None:
    class Departed(Members):
        @override
        async def member(self, guild_id: int, discord_user_id: int) -> GuildMember | None:
            if guild_id == CARD.guild_id:
                if lookup_failed:
                    raise TimeoutError
                return None
            return GuildMember(discord_user_id)

    second = VoteMessage(101, 201, 20)
    votes = Votes(
        poll_snapshot(
            status=VoteStatus.COUNTING,
            messages=(CARD, second),
            guild_id=None,
            scope=PollScope.NETWORK,
            menu=generic_menu(None),
        )
    )
    cards = Cards({100: CardReactions({"1️⃣": [99]}), 101: CardReactions({"1️⃣": [99]})})
    assert votes.snapshot.poll is not None
    changed, unreadable = await _recounter(votes, cards, Departed()).count_cards(
        votes.snapshot.id, votes.snapshot.poll.count_revision
    )
    assert changed
    assert unreadable == ()
    assert votes.casts == [(Voter.discord(99), "one", "1️⃣", False)]
