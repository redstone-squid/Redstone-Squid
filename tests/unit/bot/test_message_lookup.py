"""Fetching messages, telling deleted ones from unreadable ones."""

from typing import Any
from unittest.mock import MagicMock

import discord
import pytest

from squid.bot.app import MessageLookup, RedstoneSquid
from squid_ui.ext.discord.testing import AsyncCallRecorder
from tests.support.discord import make_layout_bot

pytestmark = [
    pytest.mark.parametrize("discord_worker_context", ["discord.gateway.message"], indirect=True),
    pytest.mark.usefixtures("discord_worker_context"),
]


def _error(status: int) -> discord.HTTPException:
    response = MagicMock(status=status, reason="")
    return discord.NotFound(response, "gone") if status == 404 else discord.Forbidden(response, "hidden")


def _bot(*, cached: object | None = None, fetch_channel: Any = None) -> Any:
    return make_layout_bot(get_channel=lambda channel_id: cached, fetch_channel=fetch_channel)


@pytest.mark.parametrize(("status", "gone"), [(404, True), (403, False)])
async def test_a_missing_or_hidden_message_is_reported_as_gone_or_unknown(status: int, gone: bool) -> None:
    channel = MagicMock(spec=discord.TextChannel)
    channel.fetch_message = AsyncCallRecorder(error=_error(status))

    lookup = await RedstoneSquid.lookup_message(_bot(cached=channel), 1, 2)

    assert lookup == MessageLookup(None, gone=gone)


@pytest.mark.parametrize(("status", "gone"), [(404, True), (403, False)])
async def test_a_deleted_channel_means_its_messages_are_gone(status: int, gone: bool) -> None:
    lookup = await RedstoneSquid.lookup_message(_bot(fetch_channel=AsyncCallRecorder(error=_error(status))), 1, 2)

    assert lookup == MessageLookup(None, gone=gone)
