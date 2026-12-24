"""Welcome relay Discord-boundary tests."""

from dataclasses import dataclass
from typing import Any, cast

import discord
import pytest
from pytest_mock import MockerFixture

from squid.bot import welcome_relay_cog as welcome_relay
from squid.core.actors import ActingContext, UserActor, current_acting_context
from squid.core.settings.domain.runtime import RuntimeSettings
from squid.runtime import BotApplication
from squid_i18n.text import NEUTRAL, discord_text, resolve_text
from squid_ui.ext.discord.testing import AsyncCallRecorder
from tests.support.discord import serve
from tests.support.services import bot_application
from tests.support.settings import RuntimeSettingsStub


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
async def test_welcome_relay_mentions_the_new_member(
    name: str,
    greeting: str,
    expected: str,
    mocker: MockerFixture,
) -> None:
    general_channel = mocker.Mock(spec=discord.TextChannel)
    fetch_channel = AsyncCallRecorder(result=general_channel)
    settings = RuntimeSettingsStub(
        RuntimeSettings(
            welcome_channel_id=10,
            welcome_relay_channel_id=20,
            welcome_forward_chance=1,
        )
    )
    bot = Bot(bot_application(settings=settings), CommunityConfig(20), 1, fetch_channel)
    cog = welcome_relay.WelcomeRelay(cast(Any, bot))
    message = cast(
        discord.Message,
        Message(Channel(10), discord.MessageType.new_member, greeting, Member(42, name, Channel(1))),
    )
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

    with current_acting_context.set(ActingContext.direct(UserActor(discord_user_id=42, guild_id=1))):
        await cog.maybe_forward_welcome_message(message)

    fetch_channel.assert_awaited_once_with(20)
    assert sent == [[expected]]
    assert len(mentions) == 1
    assert mentions[0].users is False
    assert mentions[0].roles is False
    assert mentions[0].everyone is False
    assert mentions[0].replied_user is False
