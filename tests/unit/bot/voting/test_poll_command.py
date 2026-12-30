"""Slash arguments and the composer share publication settings and authorization."""

import inspect
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest

import squid_ui.ext.discord as sd
from squid.bot.voting.cog import VoteCog
from squid.bot.voting.emoji import emoji_is_usable
from squid.bot.voting.poll_composer import PollComposer, PollDraft, parse_option_lines, parse_poll_choices
from squid.core.actors import UserActor
from squid.core.permissions.domain.catalogue import VOTE_NETWORK_CREATE, VOTE_POLL_CREATE
from squid.core.voting.domain import PollScope, ResultAnnouncement, RoleWeight, VoteKind, VoteVisibility
from squid_ui.ext.discord import CommandResult, Completed
from tests.support.discord import FakeClient


@pytest.fixture
def poll_context() -> tuple[Any, Any]:
    cog = VoteCog.__new__(VoteCog)
    account = SimpleNamespace(id=7)
    cast(Any, cog).bot = FakeClient(
        actors=SimpleNamespace(resolve=AsyncMock(return_value=UserActor(account_id=7, guild_id=10))),
        application=SimpleNamespace(
            accounts=SimpleNamespace(get_or_create_identity=AsyncMock(return_value=account)),
            votes=SimpleNamespace(
                list_role_weights=AsyncMock(return_value=[RoleWeight(10, VoteKind.GENERIC, 5, 3.0)]),
            ),
            settings=SimpleNamespace(time_zone=AsyncMock(return_value=None)),
            permissions=SimpleNamespace(
                check=AsyncMock(
                    return_value=SimpleNamespace(
                        allowed=True, allowed_nodes={VOTE_POLL_CREATE.name, VOTE_NETWORK_CREATE.name}
                    )
                )
            ),
        ),
    )
    cast(Any, cog).publisher = SimpleNamespace(
        palette=AsyncMock(return_value=("1️⃣", "2️⃣")),
        emoji_is_usable=lambda _: True,
        create_and_publish=AsyncMock(return_value=42),
    )
    request = SimpleNamespace(
        user=MagicMock(spec=discord.Member),
        guild=SimpleNamespace(id=10),
        channel=MagicMock(spec=discord.TextChannel, id=20),
        client=cog.bot,
    )
    request.user.id = 11
    return cog, request


async def invoke(cog: Any, request: Any, **kwargs: object) -> CommandResult:
    # Exercise the application handler; transport deferral belongs to sd.command.
    return await inspect.unwrap(cog.poll.callback)(cog, request, **kwargs)


async def test_preview_and_direct_publication_have_identical_settings(poll_context: tuple[Any, Any]) -> None:
    cog, request = poll_context
    arguments = {
        "question": "Best door?",
        "description": r"Pick on looks\nnot speed",
        "choices": "Red, 🔵 Blue, 🟢 Green",
        "winners": 2,
        "duration": "2h15m",
        "visibility": "anonymous_hidden",
        "scope": "network",
        "result_channel": MagicMock(spec=discord.TextChannel, id=21),
        "result_dm": True,
    }
    screen = await invoke(cog, request, **arguments)
    assert isinstance(screen, PollComposer)
    # Opening the form and submitting it unchanged must not lose anything either.
    prefill = screen.draft.form(screen.default_count).prefill
    assert (prefill["choices"], prefill["duration"]) == ("Red\n🔵 Blue\n🟢 Green", "2h15m")
    assert prefill["description"] == "Pick on looks\nnot speed"
    cog.publisher.create_and_publish.assert_not_awaited()

    async with sd.testing.stage(screen) as staged:
        await staged.press("Post poll")
        assert isinstance(screen.outcome, Completed)
    from_preview = cog.publisher.create_and_publish.call_args
    assert from_preview.kwargs["description"] == "Pick on looks\nnot speed"
    assert from_preview.kwargs["duration_seconds"] == 8100
    assert from_preview.kwargs["visibility"] is VoteVisibility.ANONYMOUS_HIDDEN
    assert from_preview.kwargs["scope"] is PollScope.NETWORK
    assert from_preview.kwargs["announcement"] == ResultAnnouncement(channel_id=21, dm_author=True)
    # Asking for several winners turns on multiple choice.
    assert (from_preview.kwargs["multiple_choice"], from_preview.kwargs["winner_count"]) == (True, 2)

    await invoke(cog, request, **arguments, preview=False)
    assert cog.publisher.create_and_publish.call_count == 2
    assert cog.publisher.create_and_publish.call_args == from_preview


@pytest.mark.parametrize(
    "arguments",
    [
        {"choices": "Red, Blue"},
        {"question": "Ready?", "choices": "Red"},
        {"question": "Ready?", "duration": "soon"},
    ],
)
async def test_an_unfinished_or_invalid_poll_opens_the_composer_with_what_was_typed(
    poll_context: tuple[Any, Any], arguments: dict[str, str]
) -> None:
    cog, request = poll_context
    screen = await invoke(cog, request, visibility="visible_live", preview=False, **arguments)
    assert isinstance(screen, PollComposer)
    assert screen.draft.question == arguments.get("question", "")
    assert screen.draft.visibility is VoteVisibility.VISIBLE_LIVE
    assert not screen.ready
    assert screen.draft.duration == arguments.get("duration", "24h")
    assert (screen.problem is None) == ("question" not in arguments)
    cog.publisher.create_and_publish.assert_not_awaited()


async def test_fixing_the_choices_in_the_form_lets_the_poll_be_posted(poll_context: tuple[Any, Any]) -> None:
    cog, request = poll_context
    screen = await invoke(cog, request, question="Ready?", choices="Red")
    assert isinstance(screen, PollComposer)
    async with sd.testing.stage(screen) as staged:
        form = await staged.press("Edit", expect="form")
        await form.submit(
            {
                "question": "Ready?",
                "choices": "Red\nBlue",
                "duration": "30m",
                "visibility": "visible_live",
            }
        )
        assert screen.problem is None
        weights = await staged.press("Vote weights", expect="form")
        await weights.submit({"role": discord.Object(6, type=discord.Role), "multiplier": "2"})
        assert staged.has_text("<@&5> 3x, <@&6> 2x")
        result = await staged.press("Result announcement", expect="form")
        await result.submit({"channel": discord.Object(21, type=discord.TextChannel), "dm_author": True})
        assert staged.has_text("posted in <#21> and sent to you by DM")
        await staged.press("Post poll")
        assert isinstance(screen.outcome, Completed)
    published = cog.publisher.create_and_publish.call_args.kwargs
    assert [option.label for option in published["menu"].options] == ["Red", "Blue"]
    assert published["duration_seconds"] == 1800
    # The server's weights are the starting point, and editing the text keeps them.
    assert {weight.role_id: weight.multiplier for weight in published["role_weights"]} == {5: 3.0, 6: 2.0}
    assert published["visibility"] is VoteVisibility.VISIBLE_LIVE
    assert published["announcement"] == ResultAnnouncement(channel_id=21, dm_author=True)


async def test_network_permission_is_rechecked_at_publish(poll_context: tuple[Any, Any]) -> None:
    cog, request = poll_context
    screen = await invoke(cog, request, question="Ready?", scope="network")
    assert isinstance(screen, PollComposer)
    cog.bot.application.permissions.check.return_value = SimpleNamespace(allowed=False)

    async with sd.testing.stage(screen) as staged:
        await staged.press("Post poll")
        assert screen.outcome is None
        assert screen.problem is not None
    cog.publisher.create_and_publish.assert_not_awaited()


def test_slash_options_cover_every_draft_setting() -> None:
    parameters = {parameter.name: parameter for parameter in cast(Any, VoteCog).poll.parameters}
    assert set(parameters) == {
        "question",
        "description",
        "choices",
        "multiple",
        "winners",
        "visibility",
        "result_channel",
        "result_dm",
        "duration",
        "scope",
        "preview",
        "starts",
        "timezone",
        "edit",
    }
    assert {choice.value for choice in parameters["visibility"].choices} == set(VoteVisibility)
    assert {choice.value for choice in parameters["scope"].choices} == set(PollScope)
    assert all(not parameter.required for parameter in parameters.values())


def test_default_choices_do_not_need_a_configured_palette() -> None:
    menu = parse_option_lines(parse_poll_choices(PollDraft().choices), guild_id=10, palette=())
    assert [(alias.emoji, option.label) for option, alias in menu.rows()] == [("👍", "Yes"), ("👎", "No")]


@pytest.mark.parametrize(
    ("available", "usable", "expected"), [(True, True, True), (True, False, False), (False, False, False)]
)
def test_custom_emojis_are_resolved_across_the_bots_servers(available: bool, usable: bool, expected: bool) -> None:
    emoji = MagicMock()
    emoji.is_usable.return_value = usable
    bot = MagicMock()
    bot.get_emoji.return_value = emoji if available else None

    assert emoji_is_usable(bot, "<:door:123456789012345678>") is expected
    bot.get_emoji.assert_called_once_with(123456789012345678)
