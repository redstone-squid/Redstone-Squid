"""Which messages a starboard may show to the people who can read it."""

from collections.abc import Collection

import discord

from squid.bot._types import GuildMessageable


def hidden_from_readers(
    source: discord.abc.Messageable, destination: GuildMessageable, sources: Collection[int]
) -> bool:
    """Whether posting would show a message to people who cannot open its channel.

    Naming the channel as one of the board's `sources` allows it. A private thread has to be
    named itself, not only its parent. Otherwise every role that opens the destination must
    also open the source, unless the source is open to everyone.
    """
    if not isinstance(source, GuildMessageable):
        return True
    if source.id in sources:
        return False
    if isinstance(source, discord.Thread):
        if source.is_private() or source.parent is None:
            return True
        if source.parent.id in sources:
            return False
        source_channel = source.parent
    else:
        source_channel = source
    guild = destination.guild
    if source_channel.permissions_for(guild.default_role).view_channel:
        return False
    destination_channel = destination.parent if isinstance(destination, discord.Thread) else destination
    return destination_channel is None or any(
        destination_channel.permissions_for(role).view_channel and not source_channel.permissions_for(role).view_channel
        for role in guild.roles
    )


def unsafe_nsfw(source: discord.abc.Messageable, message_destination: GuildMessageable) -> bool:
    """Whether mirroring would move NSFW content into a channel that is not marked so."""
    source_nsfw = isinstance(source, GuildMessageable) and source.is_nsfw()
    destination_nsfw = message_destination.is_nsfw()
    return source_nsfw and not destination_nsfw
