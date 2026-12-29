"""Sample starboard screens for the preview and the gallery."""

from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock, Mock

import discord
from whenever import Instant

from squid.bot.app import MessageLookup
from squid.bot.starboard.cog import STARBOARD_CAPABILITIES
from squid.bot.starboard.screen import StarboardScreen
from squid.bot.starboard.stars import ReadableBoard, StarsScreen
from squid.core.actors import Actor, UserActor
from squid.core.pagination import Page
from squid.core.permissions.domain.catalogue import STARBOARD_BOARD_VIEW
from squid.core.starboard.application import StarboardService, StarredPost
from squid.core.starboard.application.snapshots import StarboardSnapshot
from squid.core.starboard.models import StarboardConfig, StarboardEmoji
from tests.support.discord import FakeClient
from tests.support.grants import grants
from tests.support.services import bot_application


def starboard_settings(*, staff: bool = True, empty: bool = False) -> StarboardScreen:
    """A board that reads every channel, and one limited to two channels and turned off."""
    emojis = (StarboardEmoji(emoji="⭐", direction="up"), StarboardEmoji(emoji="💩", direction="down", position=1))
    boards = (
        StarboardConfig(id=1, guild_id=10, channel_id=77, name="starboard", emojis=emojis),
        StarboardConfig(
            id=2,
            guild_id=10,
            channel_id=78,
            name="best builds",
            required=5,
            enabled=False,
            emojis=(*emojis, StarboardEmoji(emoji="🌟", direction="up", multiplier=2, position=2)),
            sources=(30, 31),
            max_age_seconds=604800,
            require_image=True,
        ),
    )
    service = AsyncMock(spec=StarboardService)
    service.snapshots.return_value = (
        () if empty else tuple(StarboardSnapshot.capture(board, {5: 2.0}) for board in boards)
    )

    async def actor() -> Actor:
        return UserActor(discord_user_id=1, guild_id=10)

    async def any_channel(_channel_id: int) -> None:
        pass

    return StarboardScreen(
        FakeClient.serving(bot_application(starboards=service)),
        guild_id=10,
        grants=grants(*STARBOARD_CAPABILITIES) if staff else grants(STARBOARD_BOARD_VIEW),
        actor=actor,
        validate_channel=any_channel,
        role_label=lambda _role_id: "Builder",
    )


def stars(*, boards: int = 1) -> StarsScreen:
    """Three starred messages, the last of which can no longer be shown."""
    texts = {1: "Finally got the 5x5 hipster door under 10 ticks!", 2: "Guess who found a 3-tick observer clock"}
    posts = tuple(
        StarredPost(number, 30, 40 + number, Instant.now().subtract(hours=30 * number), score, 7, 100 + number)
        for number, score in ((1, 12.0), (2, 7.0), (3, 4.5))
    )
    service = AsyncMock(spec=StarboardService)
    service.top_posts.return_value = Page(posts, len(posts), next=None, prev=None)
    service.random_post.return_value = posts[1]
    everyone = Mock(spec=discord.Role)
    channel = Mock(
        spec=discord.TextChannel,
        id=30,
        guild=SimpleNamespace(id=10, roles=[everyone], default_role=everyone),
        permissions_for=lambda _role: Mock(view_channel=True),
    )

    async def lookup(_channel_id: int, message_id: int) -> MessageLookup:
        if message_id not in texts:
            return MessageLookup(None)
        message = SimpleNamespace(
            id=message_id,
            author=SimpleNamespace(
                id=40 + message_id,
                display_name="Alice",
                name="alice",
                display_avatar=SimpleNamespace(url="https://cdn.discordapp.com/embed/avatars/1.png"),
            ),
            content=texts[message_id],
            clean_content=texts[message_id],
            reference=None,
            attachments=[],
            channel=channel,
            jump_url=f"https://discord.com/channels/10/30/{message_id}",
        )
        return MessageLookup(cast(Any, message))

    readable = [
        ReadableBoard(
            StarboardConfig(id=number, guild_id=10, channel_id=77, name=name, sources=(30,)),
            channel,
        )
        for number, name in enumerate(("starboard", "best builds"), start=1)
    ]
    return StarsScreen(
        FakeClient.serving(bot_application(starboards=service), lookup_message=lookup), readable[:boards]
    )
