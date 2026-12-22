"""Discord poll creation commits its destination before waking the publisher."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, Mock

import discord
import pytest

from squid.bot.voting.publisher import DiscordPollPublisher
from squid.core.actors import UserActor
from squid.core.voting.domain import PollScope, VoteVisibility
from squid.core.voting.errors import InvalidVoteConfigurationError
from tests.support.voting import GENERIC_MENU


@pytest.mark.parametrize("scope", [PollScope.GUILD, PollScope.NETWORK])
async def test_commit_poll_and_destination_then_wake_worker(scope: PollScope) -> None:
    votes = SimpleNamespace(create_generic_poll=AsyncMock(return_value=41))
    bot = Mock(refresh_posts=AsyncMock())
    bot.application_for.return_value.votes = votes
    publisher = DiscordPollPublisher(bot)
    channel = MagicMock(spec=discord.TextChannel, id=20, guild=SimpleNamespace(id=10, me=None))
    channel.permissions_for.return_value = discord.Permissions.all()
    session_id = await publisher.create_and_publish(
        actor=UserActor(account_id=1, guild_id=10),
        channel=channel,
        question="Which?",
        visibility=VoteVisibility.ANONYMOUS_LIVE,
        duration_seconds=3600,
        menu=GENERIC_MENU,
        scope=scope,
    )
    assert session_id == 41
    kwargs = votes.create_generic_poll.await_args.kwargs
    assert kwargs["publication_channel_id"] == 20
    assert kwargs["guild_id"] == (10 if scope is PollScope.GUILD else None)
    if scope is PollScope.NETWORK:
        assert all(alias.guild_id is None for alias in kwargs["menu"].aliases)
    bot.refresh_posts.assert_awaited_once_with("vote_session", "41")


async def test_an_anonymous_poll_needs_permission_to_remove_reactions() -> None:
    bot = Mock(refresh_posts=AsyncMock())
    channel = MagicMock(spec=discord.TextChannel, id=20, guild=SimpleNamespace(id=10, me=None))
    channel.permissions_for.return_value = discord.Permissions(
        view_channel=True, send_messages=True, read_message_history=True, add_reactions=True
    )
    with pytest.raises(InvalidVoteConfigurationError, match="Manage Messages"):
        await DiscordPollPublisher(bot).create_and_publish(
            actor=UserActor(account_id=1, guild_id=10),
            channel=channel,
            question="Which?",
            visibility=VoteVisibility.ANONYMOUS_LIVE,
            duration_seconds=3600,
            menu=GENERIC_MENU,
        )
    bot.refresh_posts.assert_not_awaited()
