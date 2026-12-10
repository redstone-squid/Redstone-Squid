"""Authored formatting and copied message content survive the Discord rendering path."""

from dataclasses import replace
from types import SimpleNamespace

import discord
import pytest

import squid_ui as sl
import squid_ui.ext.discord as sd
from squid.bot.starboard.render import starboard_layout
from squid.bot.voting.rendering import render_build_edit, render_build_review, render_delete_log, render_generic_poll
from squid.core.builds.models import OtherBuild
from squid.core.messages.models import Message
from squid.core.starboard.application import EntryState
from squid.core.starboard.models import OriginMessage, StarboardConfig, StarboardEntry
from squid.core.voting.domain import (
    DEFAULT_VOTE_MENU,
    BuildEditVoteTarget,
    VoteAlias,
    VoteChoice,
    VoteKind,
    VoteMenu,
    VoteOption,
    VoteSessionResult,
    VoteStatus,
)
from squid_ui.ext.discord.testing import MessageHarness
from tests.support.voting import build_snapshot, poll_snapshot


def text_displays(payload: sd.messages.payload.MessagePayload) -> str:
    return "\n".join(
        item.content for item in payload.layout.walk_children() if isinstance(item, discord.ui.TextDisplay)
    )


@pytest.mark.parametrize("ping_author", [False, True])
def test_starboard_preserves_message_markup_and_formats_its_own_labels(ping_author: bool) -> None:
    message = MessageHarness(message_id=100, channel_id=30).source
    message.author = SimpleNamespace(
        id=42,
        name="author",
        display_name="*Author*",
        display_avatar=SimpleNamespace(url="https://example.org/avatar.png"),
    )
    message.content = "**bold** ||spoiler|| <:squid:123> <@456>\n  indented"
    message.reference = SimpleNamespace(message_id=98)
    urls = [f"https://example.org/{index}.png" for index in range(11)]
    message.attachments = [SimpleNamespace(url=url) for url in urls]
    config = StarboardConfig(
        id=1, guild_id=10, channel_id=20, name="main", display_emoji="<a:star:789>", ping_author=ping_author
    )
    state = EntryState(
        config,
        OriginMessage(id=100, message=Message(id=100, channel_id=30, author_id=42), author_is_bot=False),
        StarboardEntry(starboard_id=1, origin_message_id=100, score=3, raw_count=3),
    )

    payload = starboard_layout(state, message)
    rendered = text_displays(payload)

    assert message.content in rendered
    assert "Replying to message" in rendered
    assert r"**\*Author\***" in rendered
    assert ("<@42>" in rendered) is ping_author
    assert "<a:star:789> 3" in rendered
    assert "<#30>" in rendered
    (gallery,) = (item for item in payload.layout.walk_children() if isinstance(item, discord.ui.MediaGallery))
    assert [item.media.url for item in gallery.items] == urls[:10]


@pytest.mark.parametrize("closed", [False, True])
def test_delete_log_vote_preserves_the_original_message(closed: bool) -> None:
    content = "**original** <:squid:123> <@456>\n||spoiler||"
    snapshot = build_snapshot(
        kind=VoteKind.DELETE_LOG,
        status=VoteStatus.CLOSED if closed else VoteStatus.OPEN,
        result=VoteSessionResult.APPROVED if closed else VoteSessionResult.PENDING,
    )

    rendered = text_displays(render_delete_log(snapshot, content))

    assert "**Log content**\n" + content in rendered
    assert ("React with" in rendered) is not closed


def test_build_review_instructions_keep_custom_emoji_and_authored_markdown() -> None:
    snapshot = build_snapshot(
        menu=VoteMenu(
            DEFAULT_VOTE_MENU.options, (VoteAlias("approve", "<:yes:123>"), VoteAlias("deny", "<a:no:456>", position=1))
        )
    )

    rendered = text_displays(render_build_review(sl.section("Build", accent=None), snapshot, None))

    assert "### Review vote" in rendered
    assert "React with <:yes:123> to accept or <a:no:456> to deny." in rendered


def test_poll_tallies_keep_custom_emoji_and_literal_option_labels() -> None:
    snapshot = poll_snapshot(
        menu=VoteMenu(
            (
                VoteOption("one", VoteChoice.GENERIC, label="**One**"),
                VoteOption("two", VoteChoice.GENERIC, label="Two"),
            ),
            (VoteAlias("one", "<:yes:123>", 10), VoteAlias("two", "<a:no:456>", 10, 1)),
        )
    )

    rendered = text_displays(render_generic_poll(snapshot))

    assert r"<:yes:123> \*\*One\*\*" in rendered
    assert "<a:no:456> Two" in rendered


def test_threshold_votes_lead_with_the_net_score_they_close_on() -> None:
    snapshot = build_snapshot(votes={1: 1, 2: 1, 3: -1})

    rendered = text_displays(render_build_review(sl.section("Build", accent=None), snapshot, None))

    assert "**Score +1** · passes at +3" in rendered
    assert "2 accept, 1 deny" in rendered


def test_an_edit_card_names_each_change_and_quotes_the_reason() -> None:
    target = BuildEditVoteTarget(
        7,
        1,
        {},
        (
            ("dimensions", [9, 7, 4], [9, None, 4]),
            ("normal_opening_time", 12, 80),
            ("credits", [], [{"name": "*Sam*"}]),
            ("normal_opening_time_approximate", False, True),
        ),
        comment="Remeasured\nin game",
    )
    snapshot = build_snapshot(kind=VoteKind.BUILD_EDIT, target=target)

    rendered = text_displays(render_build_review(render_build_edit(OtherBuild(id=7), target), snapshot, None))

    assert "> Remeasured in game" in rendered
    assert "**Build dimensions**: 9 x 7 x 4 → 9 x ? x 4" in rendered
    # Both timings share the unit the longer one needs.
    assert "**Opening time**: 0.6 s → 4 s" in rendered
    assert r"**Credits**: — → \*Sam\*" in rendered
    assert "**Opening time is approximate**: No → Yes" in rendered


@pytest.mark.parametrize(
    ("result", "by_staff", "heading"),
    [
        (VoteSessionResult.APPROVED, True, "### Approved by staff · score +1"),
        (VoteSessionResult.DENIED, True, "### Denied by staff · score +1"),
        (VoteSessionResult.APPROVED, False, "### Approved · final score +1"),
    ],
)
def test_a_closed_review_says_when_staff_decided_it(result: VoteSessionResult, by_staff: bool, heading: str) -> None:
    snapshot = replace(build_snapshot(status=VoteStatus.CLOSED, result=result, votes={1: 1}), decided_by_staff=by_staff)

    rendered = text_displays(render_build_review(sl.section("Build", accent=None), snapshot, None))

    assert heading in rendered
