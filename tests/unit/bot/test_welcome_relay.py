"""Welcome relay Discord-boundary tests."""

from dataclasses import dataclass
from random import Random
from typing import Any, cast, override

import anyio
import discord
import pytest
from pytest_mock import MockerFixture

from squid.bot import welcome_relay_cog as welcome_relay
from squid.core.actors import ActingContext, UserActor, current_acting_context
from squid.core.community.application import WelcomeRelayService
from squid.core.community.domain import WelcomeRelayPolicy
from squid.core.settings.domain.runtime import RuntimeSettings
from squid.runtime import BotApplication
from squid_i18n.text import NEUTRAL, discord_text, resolve_text
from squid_ui.ext.discord.testing import AsyncCallRecorder
from tests.support.discord import serve
from tests.support.services import bot_application
from tests.support.settings import RuntimeSettingsStub


class CountingRandom(Random):
    def __init__(self) -> None:
        super().__init__(0)
        self.calls = 0

    @override
    def random(self) -> float:
        self.calls += 1
        return 0.0


@dataclass(frozen=True, slots=True)
class CommunityConfig:
    welcome_relay_channel_id: int


@dataclass
class Bot:
    application: BotApplication
    community_config: CommunityConfig
    owner_server_id: int
    get_or_fetch_messageable_channel: AsyncCallRecorder

    def __post_init__(self) -> None:
        serve(self, self.application)


@dataclass(frozen=True, slots=True)
class Channel:
    id: int


@dataclass(frozen=True, slots=True)
class Message:
    channel: Channel
    type: discord.MessageType
    system_content: str
    author: Member


@dataclass(frozen=True, slots=True)
class Member:
    id: int
    name: str
    guild: Channel


@pytest.mark.parametrize(
    ("name", "greeting", "expected"),
    [
        ("Alice", "Everyone welcome Alice!", "Everyone welcome <@42>!"),
        ("you", "Welcome, you. We hope you brought pizza.", "Welcome, <@42>!"),
    ],
)
@pytest.mark.parametrize("message_first", [False, True])
async def test_welcome_relay_forwards_once_in_either_event_order_without_cache_or_wait(
    name: str,
    greeting: str,
    expected: str,
    message_first: bool,
    mocker: MockerFixture,
) -> None:
    random_source = CountingRandom()
    service = WelcomeRelayService(
        WelcomeRelayPolicy(welcome_channel_id=10, forward_chance=1),
        random_source=random_source,
    )
    general_channel = mocker.Mock(spec=discord.TextChannel)
    fetch_channel = AsyncCallRecorder(result=general_channel)
    settings = RuntimeSettingsStub(
        RuntimeSettings(
            welcome_channel_id=10,
            welcome_relay_channel_id=20,
            welcome_forward_chance=1,
        )
    )
    bot = Bot(bot_application(welcome_relay=service, settings=settings), CommunityConfig(20), 1, fetch_channel)
    cog = welcome_relay.WelcomeRelay(cast(Any, bot))
    message = cast(
        discord.Message,
        Message(Channel(10), discord.MessageType.new_member, greeting, Member(42, name, Channel(1))),
    )
    member = cast(discord.Member, Member(42, name, Channel(1)))
    sent: list[object] = []
    mentions: list[discord.AllowedMentions] = []

    def send_to(channel: object, *, allowed_mentions: discord.AllowedMentions) -> Any:
        assert channel is general_channel
        mentions.append(allowed_mentions)

        async def send(payload: object) -> None:
            sent.append(payload)

        return send

    mocker.patch.object(welcome_relay, "send_to", side_effect=send_to)
    mocker.patch.object(
        welcome_relay, "text_node", side_effect=lambda content: discord_text(resolve_text(content, NEUTRAL))
    )
    mocker.patch.object(welcome_relay, "render_payload", side_effect=lambda nodes: nodes)

    with anyio.fail_after(0.2):
        if message_first:
            with current_acting_context.set(
                ActingContext.direct(UserActor(discord_user_id=member.id, guild_id=member.guild.id))
            ):
                await cog.maybe_forward_welcome_message(message)
            fetch_channel.assert_not_awaited()
            with current_acting_context.set(ActingContext.worker("discord.gateway.member_join")):
                await cog.track_new_member(member)
        else:
            with current_acting_context.set(ActingContext.worker("discord.gateway.member_join")):
                await cog.track_new_member(member)
            fetch_channel.assert_not_awaited()
            with current_acting_context.set(
                ActingContext.direct(UserActor(discord_user_id=member.id, guild_id=member.guild.id))
            ):
                await cog.maybe_forward_welcome_message(message)

    fetch_channel.assert_awaited_once_with(20)
    assert sent == [[expected]]
    assert random_source.calls == 1
    assert len(mentions) == 1
    assert mentions[0].users is False
    assert mentions[0].roles is False
    assert mentions[0].everyone is False
    assert mentions[0].replied_user is False
