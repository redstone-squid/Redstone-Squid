"""Create a poll with the destination used by the Discord reconciliation worker."""

from collections.abc import Sequence
from dataclasses import replace
from typing import TYPE_CHECKING

import discord

from squid.bot._types import GuildMessageable
from squid.bot.diagnostics.permissions import PERMISSION_LABELS
from squid.bot.voting.poll_composer import parse_option_lines
from squid.core.actors import Actor
from squid.core.voting.domain import PollScope, RoleWeight, VoteKind, VoteMenu, VoteVisibility
from squid.core.voting.errors import InvalidVoteConfigurationError
from squid_i18n import Text, tr

if TYPE_CHECKING:
    import squid.bot.app


class DiscordPollPublisher:
    """Publish polls into Discord channels on behalf of the composer."""

    def __init__(self, bot: squid.bot.app.RedstoneSquid) -> None:
        self._bot = bot

    async def palette(self, guild_id: int) -> tuple[str, ...]:
        """Return the guild's configured generic emoji palette."""
        preset = await self._bot.current_application().votes.emoji_preset(guild_id, VoteKind.GENERIC)
        return tuple(alias.emoji for alias in preset.menu.aliases)

    async def resolve_options(self, guild_id: int, lines: Sequence[str]) -> VoteMenu:
        """Turn written choices into stable options, filling missing emojis from the palette."""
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
        role_weights: Sequence[RoleWeight] = (),
        multiple_choice: bool = False,
        winner_count: int = 1,
        description: str = "",
    ) -> int:
        """Commit the poll and its requested channel, then wake the card publisher."""
        if scope is PollScope.NETWORK:
            # Aliases resolved against the author's guild would leave every other
            # server's card with nothing to react to.
            menu = replace(menu, aliases=tuple(replace(alias, guild_id=None) for alias in menu.aliases))
            # One server's roles mean nothing in the others.
            role_weights = ()
        self._require_access(channel, by_reaction=visibility is VoteVisibility.VISIBLE_LIVE)
        application = self._bot.application_for(actor)
        session_id = await application.votes.create_generic_poll(
            question=question,
            visibility=visibility,
            duration_seconds=duration_seconds,
            menu=menu,
            guild_id=None if scope is PollScope.NETWORK else channel.guild.id,
            scope=scope,
            publication_channel_id=channel.id,
            role_weights=role_weights,
            multiple_choice=multiple_choice,
            winner_count=winner_count,
            description=description,
        )
        await self._bot.refresh_posts("vote_session", str(session_id))
        return session_id

    @staticmethod
    def _require_access(channel: GuildMessageable, *, by_reaction: bool) -> None:
        """Refuse a channel where the card could not be posted or voted on."""
        required = [
            "view_channel",
            "send_messages_in_threads" if isinstance(channel, discord.Thread) else "send_messages",
            "read_message_history",
        ]
        if by_reaction:
            required.append("add_reactions")
        permissions = channel.permissions_for(channel.guild.me)
        missing = Text.join(", ", (PERMISSION_LABELS[name] for name in required if not getattr(permissions, name)))
        if missing:
            raise InvalidVoteConfigurationError(
                tr(t"poll-channel-permissions = I can't run this poll here until I have these permissions: {missing}.")
            )

    def _emoji_is_usable(self, emoji: str) -> bool:
        """Whether the bot has access to the emoji, including from another server."""
        parsed = discord.PartialEmoji.from_str(emoji)
        if not parsed.is_custom_emoji():
            return True
        custom = self._bot.get_emoji(parsed.id or 0)
        return custom is not None and custom.is_usable()
