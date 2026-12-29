from collections.abc import Mapping
from dataclasses import replace

import discord
import pytest

from squid.bot.voting.poll_composer import parse_option_lines, parse_poll_choices, parse_poll_duration
from squid.bot.voting.rendering import render_generic_poll
from squid.core.voting.domain import (
    Thresholds,
    Voter,
    VoteSelection,
    VoteSessionResult,
    VoteSessionSnapshot,
    VoteStatus,
    VoteVisibility,
)
from squid.core.voting.errors import InvalidVoteConfigurationError
from tests.support.voting import poll_snapshot


def poll_text(snapshot: VoteSessionSnapshot, voter_discord_ids: Mapping[Voter, int] = {}) -> str:
    payload = render_generic_poll(snapshot, voter_discord_ids)
    return "\n".join(
        child.content for child in payload.layout.walk_children() if isinstance(child, discord.ui.TextDisplay)
    )


@pytest.mark.parametrize(
    ("net", "voters", "expected"),
    [
        (3, 4, None),
        (3, 5, VoteSessionResult.APPROVED),
        (-3, 5, VoteSessionResult.DENIED),
        (1, 11, None),
    ],
)
def test_thresholds_decide_only_once_the_quorum_has_voted(
    net: float, voters: int, expected: VoteSessionResult | None
) -> None:
    assert Thresholds(3, -3, quorum=5).decide(net, voters) is expected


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
    assert "Tie between **One**, **Two**" in poll_text(closed)


def test_everything_tied_for_the_last_place_wins() -> None:
    menu = parse_option_lines(("A", "B", "C", "D"), guild_id=10, palette=("1️⃣", "2️⃣", "3️⃣", "4️⃣"))
    closed = poll_snapshot(
        status=VoteStatus.CLOSED,
        menu=menu,
        multiple_choice=True,
        winner_count=2,
        # D leads on weight alone. B and C share second place, and nobody picked A.
        selections=(
            VoteSelection(Voter.account(1), 10, "4", None, 3),
            VoteSelection(Voter.account(2), 10, "2", None, 1),
            VoteSelection(Voter.account(2), 10, "3", None, 1),
        ),
    )

    assert [option.label for option in closed.leading_options()] == ["D", "B", "C"]
    text = poll_text(closed)
    assert "Winners: **D**, **B**, **C**" in text
    assert text.count("🏆") == 3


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
    text = poll_text(snapshot, {Voter.account(42): 420, Voter.account(snapshot.author_account_id): 7})
    assert "<@420>" not in text
    assert "Poll by <@7>" in text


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


def test_only_emoji_shown_as_pictures_select_a_choice() -> None:
    lines = ["2x2 door", "👩‍💻 Developer", "<:door:123> Door", "1️⃣ First"]
    menu = parse_option_lines(lines, guild_id=10, palette=("🅰️",))
    assert [(alias.emoji, option.label) for option, alias in menu.rows()] == [
        ("🅰️", "2x2 door"),
        ("👩‍💻", "Developer"),
        ("<:door:123>", "Door"),
        ("1️⃣", "First"),
    ]


def test_option_lines_fall_back_to_the_guild_palette_for_missing_emojis() -> None:
    menu = parse_option_lines(["Red", "🔵 Blue"], guild_id=10, palette=("1️⃣", "2️⃣"))

    assert [(alias.emoji, option.label, option.id) for option, alias in menu.rows()] == [
        ("1️⃣", "Red", "1"),
        ("🔵", "Blue", "2"),
    ]


@pytest.mark.parametrize("value", ["Red,,Blue", "Red,", '"Red, Blue'])
def test_poll_choices_reject_empty_fields_and_unclosed_quotes(value: str) -> None:
    with pytest.raises(InvalidVoteConfigurationError):
        parse_poll_choices(value)
