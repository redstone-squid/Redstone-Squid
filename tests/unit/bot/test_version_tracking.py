"""Version announcements received through Discord messages."""

from types import SimpleNamespace
from typing import cast, override
from unittest.mock import AsyncMock

import discord
import pytest
from whenever import Instant

from squid.bot.version_tracking_cog import VersionTracker
from squid.core.actors import ActingContext, UserActor, current_acting_context
from squid.core.settings.domain.runtime import RuntimeSettings
from squid.core.versions.application import VersionService
from squid.core.versions.domain import Edition, MinecraftVersion, VersionEntry, parse_version_string
from tests.support.discord import make_layout_bot
from tests.support.services import bot_application
from tests.support.settings import RuntimeSettingsStub


class VersionRecorder(VersionService):
    def __init__(self) -> None:
        self.calls: list[str] = []
        self.failure: Exception | None = None

    @override
    async def add(
        self,
        version_string: str,
        *,
        edition: Edition | None = None,
        released_at: Instant | None = None,
        breaks_compatibility: bool = False,
        sort_order: int | None = None,
    ) -> VersionEntry:
        self.calls.append(version_string)
        if self.failure is not None:
            raise self.failure
        return VersionEntry(1, MinecraftVersion(*parse_version_string(version_string)))


@pytest.mark.parametrize(
    ("content", "author_id", "channel_id", "expected_calls", "expected_replies"),
    [
        ("Version added successfully: Java 1.21.4", 1, 10, [], 0),
        ("", 1, 10, [], 0),
        ("Java 1.21.4", 1, 10, [], 0),
        ("Java 1.21.4", 2, 11, [], 0),
        ("Thanks!", 2, 10, ["Thanks!"], 0),
        ("", 2, 10, [""], 0),
        ("Java 1.21.4\nRelease notes", 2, 10, ["Java 1.21.4"], 1),
        ("Bedrock 1.21.50", 3, 10, ["Bedrock 1.21.50"], 1),
    ],
)
async def test_version_announcements(
    monkeypatch: pytest.MonkeyPatch,
    content: str,
    author_id: int,
    channel_id: int,
    expected_calls: list[str],
    expected_replies: int,
) -> None:
    versions = VersionRecorder()
    bot = make_layout_bot(
        application=bot_application(
            versions=versions, settings=RuntimeSettingsStub(RuntimeSettings(version_tracker_channel_id=10))
        ),
        owner_server_id=123,
        user=SimpleNamespace(id=1, bot=True),
        community_config=SimpleNamespace(version_tracker_channel_id=10),
        get_channel=lambda channel_id: SimpleNamespace(id=channel_id),
    )
    message = cast(
        discord.Message,
        SimpleNamespace(
            guild=SimpleNamespace(id=123),
            content=content,
            author=SimpleNamespace(id=author_id, bot=author_id in (1, 3)),
            channel=SimpleNamespace(id=channel_id),
        ),
    )
    send = AsyncMock()
    monkeypatch.setattr("squid.bot.version_tracking_cog.resolve_locale", AsyncMock(return_value="en"))
    monkeypatch.setattr("squid.bot.version_tracking_cog.send_to", lambda channel: send)

    with current_acting_context.set(ActingContext.direct(UserActor(discord_user_id=author_id, guild_id=123))):
        await VersionTracker(bot).on_message_version_add(message)

    assert versions.calls == expected_calls
    assert send.await_count == expected_replies


async def test_storage_errors_propagate() -> None:
    versions = VersionRecorder()
    versions.failure = RuntimeError("storage unavailable")
    bot = make_layout_bot(
        application=bot_application(
            versions=versions, settings=RuntimeSettingsStub(RuntimeSettings(version_tracker_channel_id=10))
        ),
        owner_server_id=123,
        user=SimpleNamespace(id=1),
        community_config=SimpleNamespace(version_tracker_channel_id=10),
    )
    message = cast(
        discord.Message,
        SimpleNamespace(
            guild=SimpleNamespace(id=123),
            content="Java 1.21.4",
            author=SimpleNamespace(id=2),
            channel=SimpleNamespace(id=10),
        ),
    )

    with (
        current_acting_context.set(ActingContext.direct(UserActor(discord_user_id=2, guild_id=123))),
        pytest.raises(RuntimeError, match="storage unavailable"),
    ):
        await VersionTracker(bot).on_message_version_add(message)
