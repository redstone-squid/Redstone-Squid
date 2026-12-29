"""Where a vote session's cards are placed."""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any, cast, override
from unittest.mock import Mock

import discord
import pytest

from squid.bot.posts import vote_renderer
from squid.bot.posts.vote_renderer import PollResultRenderer, VoteSessionRenderer
from squid.core.accounts.application import AccountService
from squid.core.accounts.models import Account
from squid.core.messages.application import MessageService
from squid.core.messages.models import Message
from squid.core.settings.application import SettingsService
from squid.core.settings.domain import Setting
from squid.core.voting.application import VoteService
from squid.core.voting.domain import (
    PollScope,
    VoteKind,
    VoteMessage,
    Voter,
    VoteSelection,
    VoteSessionSnapshot,
    VoteStatus,
)
from squid.runtime import BotApplication
from tests.support.discord import make_layout_bot, serve
from tests.support.services import bot_application
from tests.support.voting import DEFAULT_DELETE_LOG_TARGET, build_snapshot, poll_snapshot

OWNER_GUILD_ID = 10
OTHER_GUILD_ID = 999


@dataclass(frozen=True)
class Guild:
    id: int


class VoteRecorder(VoteService):
    def __init__(self, snapshot: VoteSessionSnapshot) -> None:
        self.snapshot = snapshot

    @override
    async def get_session(self, vote_session_id: int) -> VoteSessionSnapshot | None:
        assert vote_session_id == self.snapshot.id
        return self.snapshot


class SettingsRecorder(SettingsService):
    def __init__(self, vote_channels: dict[int, int]) -> None:
        self.vote_channels = vote_channels

    @override
    async def publication_settings(
        self, server_ids: Iterable[int], setting: Setting
    ) -> Mapping[int, tuple[int | None, str | None]]:
        assert setting == "Vote"
        return {
            guild_id: (channel_id, "zh-CN" if guild_id == OTHER_GUILD_ID else None)
            for channel_id, guild_id in self.vote_channels.items()
            if guild_id in server_ids
        }


class AccountRecorder(AccountService):
    def __init__(self) -> None:
        pass

    @override
    async def get_accounts(self, account_ids: Sequence[int]) -> dict[int, Account]:
        return {}


@dataclass
class Bot:
    guilds: list[Guild]
    channels: dict[int, discord.TextChannel]
    application: BotApplication
    notification_site_url: str | None = None

    def __post_init__(self) -> None:
        serve(self, self.application)

    def get_guild(self, guild_id: int) -> None:
        return None

    def get_channel(self, channel_id: int) -> discord.TextChannel | None:
        return self.channels.get(channel_id)


def renderer_for(snapshot: VoteSessionSnapshot, vote_channels: dict[int, int]) -> VoteSessionRenderer[Any]:
    """A renderer whose bot sees `vote_channels` as channel id to guild id."""
    guilds = [Guild(id=guild_id) for guild_id in dict.fromkeys(vote_channels.values())]
    channels = {
        channel_id: cast(discord.TextChannel, Mock(spec=discord.TextChannel, id=channel_id, guild=Guild(id=guild_id)))
        for channel_id, guild_id in vote_channels.items()
    }
    bot = Bot(
        guilds=guilds,
        channels=channels,
        application=bot_application(
            votes=VoteRecorder(snapshot),
            settings=SettingsRecorder(vote_channels),
            accounts=AccountRecorder(),
        ),
    )
    return VoteSessionRenderer(cast(Any, bot))


async def test_a_guild_poll_is_carded_only_where_it_already_is() -> None:
    poll = poll_snapshot(
        guild_id=OWNER_GUILD_ID, scope=PollScope.GUILD, messages=(VoteMessage(100, 200, OWNER_GUILD_ID),)
    )
    renderer = renderer_for(poll, {200: OWNER_GUILD_ID, 201: OTHER_GUILD_ID})

    posts = await renderer.desired(str(poll.id), {200})

    assert posts is not None
    assert [post.channel_id for post in posts] == [200]


async def test_open_poll_without_cards_keeps_its_requested_channel_after_restart() -> None:
    snapshot = poll_snapshot(guild_id=OWNER_GUILD_ID, scope=PollScope.GUILD, messages=())
    assert snapshot.poll is not None
    snapshot = replace(
        snapshot, poll=replace(snapshot.poll, publication_channel_id=200, publication_guild_id=OWNER_GUILD_ID)
    )
    posts = await renderer_for(snapshot, {}).desired(str(snapshot.id), set())
    assert posts is not None
    assert [(post.channel_id, post.guild_id) for post in posts] == [(200, OWNER_GUILD_ID)]


async def test_an_open_network_poll_reaches_every_configured_vote_channel() -> None:
    poll = poll_snapshot(
        guild_id=OWNER_GUILD_ID, scope=PollScope.NETWORK, messages=(VoteMessage(100, 200, OWNER_GUILD_ID),)
    )
    renderer = renderer_for(poll, {200: OWNER_GUILD_ID, 201: OTHER_GUILD_ID})

    posts = await renderer.desired(str(poll.id), {200})

    assert posts is not None
    assert sorted(post.channel_id for post in posts) == [200, 201]
    assert {post.channel_id: post.guild_id for post in posts}[201] == OTHER_GUILD_ID
    rendered = {post.channel_id: str(post.payload.layout.to_components()) for post in posts}
    assert "Press a button to vote" in rendered[200]
    assert "按下按钮来投票" in rendered[201]


async def test_a_closed_network_poll_gains_no_new_cards() -> None:
    poll = replace(
        poll_snapshot(
            guild_id=OWNER_GUILD_ID, scope=PollScope.NETWORK, messages=(VoteMessage(100, 200, OWNER_GUILD_ID),)
        ),
        status=VoteStatus.CLOSED,
    )
    renderer = renderer_for(poll, {200: OWNER_GUILD_ID, 201: OTHER_GUILD_ID})

    posts = await renderer.desired(str(poll.id), {200})

    assert posts is not None
    assert [post.channel_id for post in posts] == [200]


async def test_a_closed_poll_announces_its_result_beside_each_card() -> None:
    poll = replace(
        poll_snapshot(
            status=VoteStatus.CLOSED,
            messages=(VoteMessage(100, 200, OWNER_GUILD_ID), VoteMessage(101, 201, OTHER_GUILD_ID)),
        ),
        selections=(VoteSelection(Voter.discord(5), OWNER_GUILD_ID, "one", "1️⃣", 1.0),),
    )
    channels = {200: OWNER_GUILD_ID, 201: OTHER_GUILD_ID}

    async def announced(snapshot: VoteSessionSnapshot) -> dict[int, str]:
        posts = await PollResultRenderer(renderer_for(snapshot, channels).bot).desired(str(snapshot.id), set())
        assert posts is not None
        return {post.channel_id: str(post.payload.layout.to_components()) for post in posts}

    rendered = await announced(poll)
    assert "One" in rendered[200]
    assert f"/{OWNER_GUILD_ID}/200/100" in rendered[200]
    assert f"/{OTHER_GUILD_ID}/201/101" in rendered[201]
    assert await announced(replace(poll, status=VoteStatus.OPEN)) == {}
    assert await announced(replace(poll, selections=())) == {}


async def test_a_deleted_vote_target_is_shown_from_its_stored_copy(monkeypatch: pytest.MonkeyPatch) -> None:
    """Voters still see the message they are judging after it disappears from Discord."""
    snapshot = build_snapshot(kind=VoteKind.DELETE_LOG)
    rendered: list[str] = []
    fetched: list[tuple[int, int]] = []

    async def fetch_stored_message(channel_id: int, message_id: int) -> None:
        fetched.append((channel_id, message_id))

    class StoredMessages(MessageService):
        def __init__(self) -> None:
            pass

        @override
        async def get(self, message_id: int) -> Message:
            return Message(id=message_id, channel_id=1, author_id=2, content="the stored text")

    def render(snapshot: VoteSessionSnapshot, content: str) -> object:
        rendered.append(content)
        return object()

    bot = make_layout_bot(
        fetch_stored_message=fetch_stored_message,
        application=bot_application(messages=StoredMessages(), settings=SettingsRecorder({})),
    )
    renderer = VoteSessionRenderer(cast(Any, bot))

    monkeypatch.setattr(vote_renderer, "render_delete_log", render)

    await renderer._delete_log(snapshot, {})

    assert fetched == [(DEFAULT_DELETE_LOG_TARGET.channel_id, DEFAULT_DELETE_LOG_TARGET.message_id)]
    assert rendered == ["the stored text"]
