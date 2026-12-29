"""A sample starboard settings screen for the preview and the gallery."""

from unittest.mock import AsyncMock

from squid.bot.starboard.cog import STARBOARD_CAPABILITIES
from squid.bot.starboard.screen import StarboardScreen
from squid.core.actors import Actor, UserActor
from squid.core.permissions.domain.catalogue import STARBOARD_BOARD_VIEW
from squid.core.starboard.application import StarboardService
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
