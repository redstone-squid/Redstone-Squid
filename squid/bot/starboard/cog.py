"""Discord listeners and configuration commands for starboards."""

import contextlib
from collections.abc import Iterable
from typing import TYPE_CHECKING, ClassVar, Self, override

import discord
from discord import app_commands
from whenever import Instant

import squid_ui as ui
import squid_ui.ext.discord as sd
from squid.bot._types import GuildMessageable
from squid.bot.reactions import ReactionClearEvent, ReactionEvent, ReactionFilter, reaction_handler
from squid.bot.starboard.debounce import EntryDebouncer, EntryKey
from squid.bot.starboard.mirrors import mirrored_origin
from squid.bot.starboard.screen import StarboardScreen
from squid.bot.starboard.spec import StarboardExports, extension
from squid.bot.starboard.stars import ReadableBoard, StarsScreen
from squid.bot.utils.permissions import Grants, enforce, hide_unless
from squid.core.actors import Actor, UserActor
from squid.core.errors import ValidationError
from squid.core.i18n import tr
from squid.core.messages.models import Message
from squid.core.permissions.domain.catalogue import (
    STARBOARD_BOARD_CREATE,
    STARBOARD_BOARD_DELETE,
    STARBOARD_BOARD_EDIT,
    STARBOARD_BOARD_RECOUNT,
    STARBOARD_BOARD_VIEW,
    STARBOARD_EMOJI_EDIT,
    STARBOARD_WEIGHT_EDIT,
)
from squid.core.permissions.errors import DiscordMemberServiceUnavailableError
from squid.core.posts.domain import StarboardEntryKey
from squid.core.starboard.models import OriginMessage
from squid_ui.ext.discord import Cog, CommandResult, Request
from squid_ui.ext.discord.commands import to_locale_str

if TYPE_CHECKING:
    import squid.bot.app

STARBOARD_CAPABILITIES = (
    STARBOARD_BOARD_VIEW,
    STARBOARD_BOARD_CREATE,
    STARBOARD_BOARD_EDIT,
    STARBOARD_BOARD_DELETE,
    STARBOARD_BOARD_RECOUNT,
    STARBOARD_EMOJI_EDIT,
    STARBOARD_WEIGHT_EDIT,
)
"""Every node this cog gates on.

The group gate is `any` of these rather than the view node alone: each is
separately grantable, so someone handed only `starboard.board.recount` has to be
able to reach the group that contains it.
"""


class StarboardCog[BotT: squid.bot.app.RedstoneSquid](Cog[BotT]):
    """Mirror messages after their weighted reactions cross configured thresholds.

    A reaction on a starboard post counts as a reaction on the message it shows. A member still
    has one vote per message, so taking back either reaction withdraws it.
    """

    reaction_filter: ClassVar[ReactionFilter] = ReactionFilter(guild_only=True)

    def __init__(self, bot: BotT) -> None:
        super().__init__(bot)
        self._debouncer = EntryDebouncer(self._refresh_key, bot.background_tasks)

    @override
    async def cog_unload(self) -> None:
        await self._debouncer.close()

    @reaction_handler("add")
    async def on_reaction_add(self, event: ReactionEvent) -> None:
        payload = event.payload
        assert payload.guild_id is not None  # The subscription is guild-only.
        if event.emoji not in await self.bot.current_application().starboards.relevant_emojis(payload.guild_id):
            return
        message = await event.message()
        member = await event.member(humans_only=True)
        if message is None or member is None:
            return
        if await event.message(own=True) is not None:
            origin = await mirrored_origin(self.bot.current_application(), message.id)
            if origin is None or origin.guild_id != member.guild.id:
                return
        else:
            origin = self._origin(message, member.guild)
        voter = UserActor(
            discord_user_id=member.id,
            guild_id=member.guild.id,
            discord_role_ids=frozenset(role.id for role in member.roles),
        )
        result = await self.bot.application_for(voter).starboards.record_vote(
            origin, event.emoji, channels=await self._readable_through(origin)
        )
        if result.remove_reaction:
            with contextlib.suppress(discord.NotFound, discord.Forbidden):
                await message.remove_reaction(payload.emoji, member)
        self._schedule(result.keys)

    @reaction_handler("remove")
    async def on_reaction_remove(self, event: ReactionEvent) -> None:
        # An existing vote may predate a board being disabled or changing its emoji.
        application = self.bot.current_application()
        keys = await application.starboards.withdraw_vote(event.payload.message_id, event.emoji)
        if not keys and (origin := await mirrored_origin(application, event.payload.message_id)) is not None:
            keys = await application.starboards.withdraw_vote(origin.id, event.emoji)
        self._schedule(keys)

    @reaction_handler("clear")
    async def on_reaction_clear(self, event: ReactionClearEvent) -> None:
        self._schedule(await self.bot.current_application().starboards.clear_votes(event.payload.message_id))

    @reaction_handler("clear_emoji")
    async def on_reaction_clear_emoji(self, event: ReactionClearEvent) -> None:
        self._schedule(
            await self.bot.current_application().starboards.clear_votes(event.payload.message_id, event.emoji)
        )

    @Cog.listener()
    async def on_raw_message_edit(self, payload: discord.RawMessageUpdateEvent) -> None:
        self._schedule(await self.bot.current_application().starboards.entries_linking_edits(payload.message_id))

    @Cog.listener()
    async def on_raw_message_delete(self, payload: discord.RawMessageDeleteEvent) -> None:
        # A deleted *post* is tombstoned by the shared message listener and repaired by
        # the reconciler, so only the origin's disappearance is starboard business.
        self._schedule(await self.bot.current_application().starboards.mark_origin_deleted(payload.message_id))

    @Cog.listener()
    async def on_raw_bulk_message_delete(self, payload: discord.RawBulkMessageDeleteEvent) -> None:
        # A channel purge arrives only as this event, never as individual deletes.
        self._schedule(await self.bot.current_application().starboards.mark_origins_deleted(payload.message_ids))

    async def recount(self, message: discord.Message) -> tuple[EntryKey, ...]:
        """Replace one source message's starboard votes with the reactions it and its posts have now.

        Use this to repair votes lost while the bot was offline. It reads every user of
        every starboard emoji on the message and looks up their roles, so callers must limit
        how often it runs.

        Returns:
            The entries whose score was recomputed; their posts are refreshed. A message
            outside a guild has no starboards, so it returns an empty tuple.

        Raises:
            DiscordMemberServiceUnavailableError: If Discord could not look up every voter.
        """
        guild = message.guild
        if guild is None:
            return ()
        relevant = await self.bot.current_application().starboards.relevant_emojis(guild.id)
        reactors: list[tuple[int, str]] = []
        # The source comes last, because its reaction wins when someone reacted differently on a post.
        for copy in (*await self._mirrors(guild.id, message.id), message):
            for reaction in copy.reactions:
                emoji = str(reaction.emoji)
                if emoji in relevant:
                    reactors.extend([(user.id, emoji) async for user in reaction.users(limit=None) if not user.bot])
        user_ids = {user_id for user_id, _ in reactors}
        members = await self.bot.members.resolve(guild, user_ids)
        if members.keys() != user_ids:
            # A partial count would delete the votes of everyone Discord could not find.
            raise DiscordMemberServiceUnavailableError(context={"guild_id": guild.id})
        reactions = tuple(
            (
                UserActor(
                    discord_user_id=user_id,
                    guild_id=guild.id,
                    discord_role_ids=frozenset(role.id for role in member.roles),
                ),
                emoji,
            )
            for user_id, emoji in reactors
            if (member := members[user_id]) is not None
        )
        origin = self._origin(message, guild)
        keys = await self.bot.current_application().starboards.recount(
            origin, reactions, channels=await self._readable_through(origin)
        )
        self._schedule(keys)
        return keys

    async def _readable_through(self, origin: OriginMessage) -> tuple[int, ...]:
        """The channels a board may name to read this message: its own and, in a thread, the parent."""
        channel = await self.bot.get_or_fetch_messageable_channel(origin.channel_id)
        if isinstance(channel, discord.Thread):
            return channel.id, channel.parent_id
        return (origin.channel_id,)

    async def _mirrors(self, guild_id: int, origin_message_id: int) -> list[discord.Message]:
        """Fetch the starboard posts showing a message, leaving out any the bot can no longer read."""
        application = self.bot.current_application()
        mirrors: list[discord.Message] = []
        for board in await application.starboards.list_for_guild(guild_id):
            key = str(StarboardEntryKey(board.id, origin_message_id))
            for post in await application.posts.list_for_resource("starboard_entry", key):
                lookup = await self.bot.lookup_message(post.channel_id, post.message_id)
                if lookup.message is not None:
                    mirrors.append(lookup.message)
        return mirrors

    def _schedule(self, keys: Iterable[EntryKey]) -> None:
        for key in keys:
            self._debouncer.schedule(key)

    @staticmethod
    def _origin(message: discord.Message, guild: discord.Guild) -> OriginMessage:
        """Read the source-message details starboard policy is decided from."""
        channel_nsfw = bool(getattr(message.channel, "is_nsfw", lambda: False)())
        has_image = any((item.content_type or "").startswith("image/") for item in message.attachments) or any(
            embed.image.url or embed.thumbnail.url for embed in message.embeds
        )
        return OriginMessage(
            id=message.id,
            author_is_bot=message.author.bot,
            is_nsfw=channel_nsfw,
            has_image=has_image,
            message=Message(
                id=message.id,
                guild_id=guild.id,
                channel_id=message.channel.id,
                author_id=message.author.id,
                created_at=Instant(message.created_at),
            ),
        )

    async def _refresh_key(self, key: EntryKey) -> None:
        """Request a prompt refresh after the durable score update.

        Reaction bursts share a debounced refresh. Database-triggered work remains
        available if the process stops before this callback runs.
        """
        starboard_id, origin_message_id = key
        await self.bot.refresh_posts("starboard_entry", str(StarboardEntryKey(starboard_id, origin_message_id)))

    @sd.command(
        name=to_locale_str(tr(t"command-starboard-name = starboard")),
        description=to_locale_str(tr(t"command-starboard-help = Configure this server's starboards")),
        defer="private",
    )
    @app_commands.guild_only()
    @hide_unless(manage_guild=True)
    async def starboard(self, request: Request[Self, BotT]) -> StarboardScreen:
        """Open capability-aware starboard configuration."""
        await enforce(request, *STARBOARD_CAPABILITIES, mode="any")
        guild = request.guild
        assert guild is not None

        grants = await Grants.load(request, *STARBOARD_CAPABILITIES)

        async def validate_channel(channel_id: int) -> None:
            channel = guild.get_channel(channel_id)
            if not isinstance(channel, discord.TextChannel):
                raise ValidationError(
                    tr(t"starboard-destination-must-be-text = That destination is not a text channel in this server.")
                )
            permissions = channel.permissions_for(guild.me)
            if not (permissions.view_channel and permissions.send_messages and permissions.read_message_history):
                raise ValidationError(
                    tr(
                        t"starboard-channel-permissions-required = I need View Channel, Send "
                        t"Messages, and Read Message History there."
                    )
                )

        async def actor() -> Actor:
            return await request.client.actors.resolve(request, refresh=True)

        return StarboardScreen(
            self.bot,
            guild_id=guild.id,
            grants=grants,
            actor=actor,
            validate_channel=validate_channel,
            role_label=lambda role_id: (
                role.name
                if (role := guild.get_role(role_id)) is not None
                else tr(t"starboard-unknown-role = Deleted role")
            ),
        )

    @sd.command(
        name=to_locale_str(tr(t"command-stars-name = stars")),
        description=to_locale_str(tr(t"command-stars-help = See this server's top starred messages, or a random one")),
        defer="private",
    )
    @app_commands.guild_only()
    async def stars(self, request: Request[Self, BotT]) -> CommandResult:
        """Browse the starboards whose channels the caller can read."""
        if request.guild is None or not isinstance(request.user, discord.Member):
            return None
        boards = await self.bot.current_application().starboards.list_for_guild(request.guild.id)
        here = request.channel
        readable = ReadableBoard.among(
            boards, request.user, allow_nsfw=isinstance(here, GuildMessageable) and here.is_nsfw()
        )
        if not readable:
            return ui.status(tr(t"stars-no-boards = This server has no starboard you can read here."))
        return StarsScreen(self.bot, readable)


async def setup(bot: squid.bot.app.RedstoneSquid) -> None:
    ctx = bot.extension_manager.setup_context(extension)
    cog = StarboardCog(bot)
    await bot.add_cog(cog)
    ctx.publish(StarboardExports(recount=cog.recount))
