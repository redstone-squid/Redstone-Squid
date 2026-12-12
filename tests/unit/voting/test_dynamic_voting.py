from collections.abc import Mapping
from dataclasses import replace

import discord
import pytest

from squid.bot.voting.poll_wizard import parse_option_lines, parse_poll_choices, parse_poll_duration
from squid.bot.voting.rendering import render_generic_poll
from squid.core.actors import UserActor
from squid.core.permissions.domain.catalogue import VOTE_WEIGHT_STAFF
from squid.core.voting.application import RoleVoteWeightPolicy
from squid.core.voting.domain import (
    RoleWeight,
    VoteKind,
    Voter,
    VoteSelection,
    VoteSessionResult,
    VoteSessionSnapshot,
    VoteStatus,
    VoteVisibility,
)
from squid.core.voting.errors import InvalidVoteConfigurationError
from tests.support.voting import poll_snapshot

STAFF = frozenset({VOTE_WEIGHT_STAFF.name})


def poll_text(snapshot: VoteSessionSnapshot, voter_discord_ids: Mapping[Voter, int] = {}) -> str:
    payload = render_generic_poll(snapshot, voter_discord_ids)
    return "\n".join(
        child.content for child in payload.layout.walk_children() if isinstance(child, discord.ui.TextDisplay)
    )


async def test_role_policy_uses_highest_matching_multiplier_and_staff_fallback() -> None:
    async def weights(guild_id: int, kind: str) -> tuple[RoleWeight, ...]:
        assert (guild_id, kind) == (10, VoteKind.GENERIC)
        return (
            RoleWeight(10, VoteKind.GENERIC, 20, 1.5),
            RoleWeight(10, VoteKind.GENERIC, 30, 2.5),
        )

    policy = RoleVoteWeightPolicy(weights)
    snapshot = poll_snapshot()

    assert (
        await policy.calculate(
            UserActor(account_id=1, discord_user_id=100, guild_id=10, discord_role_ids=frozenset({20, 30})), snapshot
        )
        == 2.5
    )
    assert (
        await policy.calculate(UserActor(account_id=1, discord_user_id=100, guild_id=10, capabilities=STAFF), snapshot)
        == 3
    )
    assert await policy.calculate(UserActor(account_id=1, discord_user_id=100, guild_id=10), snapshot) == 1


def test_generic_tallies_keep_raw_counts_separate_from_weights() -> None:
    snapshot = poll_snapshot(
        selections=(
            VoteSelection(Voter.account(1), 10, "one", "1️⃣", 1),
            VoteSelection(Voter.account(2), 10, "one", "1️⃣", 3),
            VoteSelection(Voter.account(3), 10, "two", "2️⃣", 2),
        )
    )

    assert snapshot.raw_tallies() == {"one": 2, "two": 1}
    assert snapshot.weighted_tallies() == {"one": 4, "two": 2}


def test_hidden_poll_suppresses_live_totals_and_reports_tie_at_close() -> None:
    hidden = poll_snapshot(
        visibility=VoteVisibility.ANONYMOUS_HIDDEN,
        selections=(
            VoteSelection(Voter.account(1), 10, "one", "1️⃣", 2),
            VoteSelection(Voter.account(2), 10, "two", "2️⃣", 2),
        ),
    )
    closed = replace(hidden, status=VoteStatus.CLOSED, result=VoteSessionResult.CANCELLED)

    assert not hidden.shows_tallies
    assert closed.shows_tallies
    assert "%" not in poll_text(hidden)
    assert "Tie: One, Two" in poll_text(closed)


@pytest.mark.parametrize(
    "visibility",
    [VoteVisibility.ANONYMOUS_LIVE, VoteVisibility.ANONYMOUS_HIDDEN],
)
def test_anonymous_polls_strip_the_voter_reaction(visibility: VoteVisibility) -> None:
    snapshot = poll_snapshot(
        visibility=visibility,
        selections=(VoteSelection(Voter.account(42), 10, "one", "1️⃣", 1),),
    )

    assert snapshot.is_anonymous
    assert "<@420>" not in poll_text(snapshot, {Voter.account(42): 420})


@pytest.mark.parametrize(
    ("visibility", "status", "anonymous", "shows_tallies"),
    [
        (VoteVisibility.ANONYMOUS_LIVE, VoteStatus.OPEN, True, True),
        (VoteVisibility.ANONYMOUS_LIVE, VoteStatus.CLOSED, True, True),
        (VoteVisibility.VISIBLE_LIVE, VoteStatus.OPEN, False, True),
        (VoteVisibility.VISIBLE_LIVE, VoteStatus.CLOSED, False, True),
        (VoteVisibility.ANONYMOUS_HIDDEN, VoteStatus.OPEN, True, False),
        (VoteVisibility.ANONYMOUS_HIDDEN, VoteStatus.CLOSED, True, True),
    ],
)
def test_poll_visibility_matrix(
    visibility: VoteVisibility,
    status: VoteStatus,
    anonymous: bool,
    shows_tallies: bool,
) -> None:
    snapshot = poll_snapshot(visibility=visibility, status=status)

    assert snapshot.is_anonymous is anonymous
    assert snapshot.shows_tallies is shows_tallies


@pytest.mark.parametrize(
    ("value", "seconds"),
    [("1m", 60), ("2h15m", 8100)],
)
def test_poll_duration_parser(value: str, seconds: int) -> None:
    assert parse_poll_duration(value) == seconds


@pytest.mark.parametrize("value", ["59s", "31d", "30d1s"])
def test_poll_duration_parser_rejects_out_of_range_values(value: str) -> None:
    with pytest.raises(InvalidVoteConfigurationError):
        parse_poll_duration(value)


def test_option_lines_fall_back_to_the_guild_palette_for_missing_emojis() -> None:
    menu = parse_option_lines(["Red", "🔵 | Blue"], guild_id=10, palette=("1️⃣", "2️⃣"))

    assert [(alias.emoji, option.label, option.id) for option, alias in menu.rows()] == [
        ("1️⃣", "Red", "1"),
        ("🔵", "Blue", "2"),
    ]


@pytest.mark.parametrize("value", ["Red,,Blue", "Red,", '"Red, Blue'])
def test_poll_choices_reject_empty_fields_and_unclosed_quotes(value: str) -> None:
    with pytest.raises(InvalidVoteConfigurationError):
        parse_poll_choices(value)
