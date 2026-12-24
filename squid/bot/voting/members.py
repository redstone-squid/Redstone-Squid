"""Read the roles a voter holds in a guild."""

from typing import TYPE_CHECKING

import discord

from squid.bot.actors import has_manage_server
from squid.core.permissions.errors import DiscordMemberServiceUnavailableError
from squid.core.voting.domain import GuildMember

if TYPE_CHECKING:
    import squid.bot.app


def guild_member(member: discord.Member) -> GuildMember:
    """Describe a Discord member the way voting weighs it."""
    return GuildMember(member.id, frozenset(role.id for role in member.roles), has_manage_server(member))


class ReactingMembers:
    """Read a reacting user's roles, for recounting Discord-only sessions."""

    def __init__(self, bot: squid.bot.app.RedstoneSquid) -> None:
        self._bot = bot

    async def member(self, guild_id: int, discord_user_id: int) -> GuildMember | None:
        guild = self._bot.get_guild(guild_id)
        members = await self._bot.members.resolve(guild, (discord_user_id,)) if guild is not None else {}
        if discord_user_id not in members:
            msg = "Discord could not resolve the reacting member."
            raise DiscordMemberServiceUnavailableError(msg, context={"guild_id": guild_id})
        member = members[discord_user_id]
        return None if member is None else guild_member(member)
