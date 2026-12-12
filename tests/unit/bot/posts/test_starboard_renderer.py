"""Mirrors must respect the NSFW status of supported Discord channel types."""

from unittest.mock import Mock

import discord
import pytest

from squid.bot.posts.starboard_renderer import _unsafe_nsfw


@pytest.mark.parametrize("destination_nsfw", [False, True])
def test_mature_posts_only_reach_mature_channels(destination_nsfw: bool) -> None:
    source = Mock(spec=discord.TextChannel, is_nsfw=Mock(return_value=True))
    destination = Mock(spec=discord.TextChannel, is_nsfw=Mock(return_value=destination_nsfw))
    assert _unsafe_nsfw(source, destination) is not destination_nsfw
