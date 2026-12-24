"""Reading a reacting voter's membership."""

from unittest.mock import AsyncMock, Mock

import discord
import pytest

from squid.bot.voting.members import ReactingMembers
from squid.core.permissions.errors import DiscordMemberServiceUnavailableError


async def test_recount_distinguishes_unavailable_gateway_membership_from_a_departure() -> None:
    guild = Mock(spec=discord.Guild, id=1)
    bot = Mock(get_guild=Mock(return_value=guild), members=Mock(resolve=AsyncMock(side_effect=[{}, {10: None}])))
    adapter = ReactingMembers(bot)
    with pytest.raises(DiscordMemberServiceUnavailableError):
        await adapter.member(1, 10)
    assert await adapter.member(1, 10) is None
