"""Deciding whether a starboard entry should be mirrored, and what it shows."""

import logging
from collections.abc import Collection, Sequence, Set
from typing import TYPE_CHECKING, final, override

import discord

import squid_ui.ext.discord as sd
from squid.bot._types import GuildMessageable
from squid.bot.i18n import resolve_locale
from squid.bot.posts.renderer import DesiredPost, KeptPost, PostRenderer
from squid.bot.starboard.render import starboard_layout
from squid.core.posts.domain import ResourceKind, StarboardEntryKey
from squid.core.starboard.domain import entry_should_be_posted

if TYPE_CHECKING:
    import squid.bot.app

logger = logging.getLogger(__name__)


@final
class StarboardEntryRenderer[BotT: squid.bot.app.RedstoneSquid](PostRenderer):
    """Mirror a message into a starboard channel while its score warrants it."""

    resource_kind: ResourceKind = "starboard_entry"
    repost_if_deleted: bool = True
    """Replace an unavailable mirror when the entry still qualifies for publication."""

    def __init__(self, bot: BotT) -> None:
        self.bot = bot

    @override
    async def desired(self, resource_key: str, live_channels: Set[int]) -> Sequence[DesiredPost | KeptPost] | None:
        key = StarboardEntryKey.parse(resource_key)
        application = self.bot.current_application()
        state = await application.starboards.entry_state(key.starboard_id, key.origin_message_id)
        if state is None:
            return None

        if not entry_should_be_posted(
            state.config,
            state.entry.score,
            origin_present=state.origin.present,
            currently_posted=bool(live_channels),
        ):
            return ()

        # A source that is deleted or that the bot may no longer read cannot be rendered again. Its
        # mirrors are left alone and no new one is posted.
        kept = [KeptPost(channel_id) for channel_id in live_channels]
        if not state.origin.present:
            return kept
        lookup = await self.bot.lookup_message(state.origin.channel_id, state.origin.id)
        if lookup.gone:
            # Deleted while the bot was offline. Recording it queues the other boards' entries
            # for a render that applies their own link_deletes settings.
            await application.starboards.mark_origin_deleted(state.origin.id)
            return () if state.config.link_deletes else kept
        origin = lookup.message
        if origin is None:
            return kept
        message_destination = await self._channel(state.config.channel_id)
        if message_destination is None or _unsafe_nsfw(origin.channel, message_destination):
            return ()
        if _hidden_from_readers(origin.channel, message_destination, state.config.sources or ()):
            # An existing post may predate the channel becoming private, so it is left to staff.
            return kept

        mentions = (
            discord.AllowedMentions(everyone=False, roles=False, users=(origin.author,), replied_user=False)
            if state.config.ping_author
            else sd.delivery.no_mentions()
        )
        locale = await resolve_locale(origin, self.bot)
        return [
            DesiredPost(
                channel_id=state.config.channel_id,
                guild_id=state.config.guild_id,
                surface="starboard_entry",
                payload=starboard_layout(state, origin, locale=locale),
                allowed_mentions=mentions,
            )
        ]

    @override
    async def after_send(self, resource_key: str, message: discord.Message) -> None:
        """Add the board's enabled baseline reactions to a newly sent mirror."""
        key = StarboardEntryKey.parse(resource_key)
        state = await self.bot.current_application().starboards.entry_state(key.starboard_id, key.origin_message_id)
        if state is None:
            return
        for item in state.config.emojis:
            enabled = state.config.autoreact_upvote if item.direction == "up" else state.config.autoreact_downvote
            if not enabled:
                continue
            try:
                await message.add_reaction(item.emoji)
            except discord.Forbidden:
                logger.debug("Missing permission to autoreact on a starboard post")
                return
            except discord.HTTPException:
                # Such as a deleted custom emoji. Raising would leave the sent mirror unrecorded, so it never updates.
                logger.warning("Failed to add a starboard reaction", exc_info=True)

    async def _channel(self, channel_id: int) -> GuildMessageable | None:
        channel = await self.bot.get_or_fetch_messageable_channel(channel_id)
        return channel if isinstance(channel, GuildMessageable) else None


def _hidden_from_readers(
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


def _unsafe_nsfw(source: discord.abc.Messageable, message_destination: GuildMessageable) -> bool:
    """Whether mirroring would move NSFW content into a channel that is not marked so."""
    source_nsfw = isinstance(source, GuildMessageable) and source.is_nsfw()
    destination_nsfw = message_destination.is_nsfw()
    return source_nsfw and not destination_nsfw
