"""Create a poll with the destination used by the Discord reconciliation worker."""

from collections.abc import Sequence
from dataclasses import replace
from typing import TYPE_CHECKING

import discord

from squid.bot._types import GuildMessageable
from squid.bot.voting.poll_wizard import parse_option_lines
from squid.core.actors import Actor
from squid.core.permissions.domain.catalogue import VOTE_NETWORK_CREATE
from squid.core.voting.domain import PollScope, VoteKind, VoteMenu, VoteVisibility

if TYPE_CHECKING:
    import squid.bot.app


class DiscordPollPublisher:
    """Publish polls into Discord channels on behalf of the wizard."""

    def __init__(self, bot: squid.bot.app.RedstoneSquid) -> None:
        self._bot = bot

    async def palette(self, guild_id: int) -> tuple[str, ...]:
        """Return the guild's configured generic emoji palette."""
        preset = await self._bot.current_application().votes.emoji_preset(guild_id, VoteKind.GENERIC)
        return tuple(alias.emoji for alias in preset.menu.aliases)

    async def resolve_options(self, guild_id: int, lines: Sequence[str]) -> VoteMenu:
        """Turn wizard option lines into stable options, filling aliases from the palette."""
        return parse_option_lines(
            lines,
            guild_id=guild_id,
            palette=await self.palette(guild_id),
            emoji_is_usable=self._emoji_is_usable,
        )

    async def create_and_publish(
        self,
        *,
        actor: Actor,
        channel: GuildMessageable,
        question: str,
        visibility: VoteVisibility,
        duration_seconds: int,
        menu: VoteMenu,
        scope: PollScope = PollScope.GUILD,
    ) -> int:
        """Commit the poll and its requested channel, then wake the card publisher."""
        if scope is PollScope.NETWORK:
            # Aliases resolved against the author's guild would leave every other
            # server's card with nothing to react to.
            menu = replace(menu, aliases=tuple(replace(alias, guild_id=None) for alias in menu.aliases))
        application = self._bot.application_for(actor)
        session_id = await application.votes.create_generic_poll(
            question=question,
            visibility=visibility,
            duration_seconds=duration_seconds,
            menu=menu,
            guild_id=None if scope is PollScope.NETWORK else channel.guild.id,
            scope=scope,
            publication_channel_id=channel.id,
        )
        await self._bot.refresh_posts("vote_session", str(session_id))
        return session_id

    async def may_create_network(self, member: discord.Member) -> bool:
        """Whether `member` may publish a poll into every server's vote channel."""
        subject = await self._bot.actors.resolve(member)
        return (await self._bot.current_application().permissions.check(subject, VOTE_NETWORK_CREATE)).allowed

    def _emoji_is_usable(self, emoji: str) -> bool:
        """Whether the bot has access to the emoji, including from another server."""
        parsed = discord.PartialEmoji.from_str(emoji)
        if not parsed.is_custom_emoji():
            return True
        custom = self._bot.get_emoji(parsed.id or 0)
        return custom is not None and custom.is_usable()
