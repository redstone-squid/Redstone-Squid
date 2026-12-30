"""Create a poll with the destination used by the Discord reconciliation worker."""

import logging
from collections.abc import Sequence
from dataclasses import replace
from typing import TYPE_CHECKING

import discord
from whenever import Instant

from squid.bot._types import GuildMessageable
from squid.bot.diagnostics.permissions import PERMISSION_LABELS
from squid.bot.voting.emoji import emoji_is_usable
from squid.core.accounts.domain import IdentityProvider
from squid.core.actors import ActingContext, Actor
from squid.core.errors import AuthorizationError
from squid.core.voting.domain import (
    DEFAULT_ANNOUNCEMENT,
    PollScope,
    ResultAnnouncement,
    RoleWeight,
    VoteKind,
    VoteMenu,
    VoteVisibility,
)
from squid.core.voting.errors import InvalidVoteConfigurationError
from squid.core.voting.schedules import ScheduledPoll
from squid_i18n import Text, tr

if TYPE_CHECKING:
    import squid.bot.app


logger = logging.getLogger(__name__)

_ANNOUNCEMENT_CHANNEL_UNAVAILABLE = tr(
    t"poll-announce-unavailable = You can't post in the channel chosen for the result. Choose another."
)


class DiscordPollPublisher:
    """Publish polls into Discord channels on behalf of the composer."""

    def __init__(self, bot: squid.bot.app.RedstoneSquid) -> None:
        self._bot = bot

    async def palette(self, guild_id: int) -> tuple[str, ...]:
        """Return the guild's configured generic emoji palette."""
        preset = await self._bot.current_application().votes.emoji_preset(guild_id, VoteKind.GENERIC)
        return tuple(alias.emoji for alias in preset.menu.aliases)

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
        announcement: ResultAnnouncement = DEFAULT_ANNOUNCEMENT,
        description: str = "",
        starts: Instant | None = None,
        replace_schedule: int | None = None,
    ) -> int:
        """Commit the poll and its requested channel, then wake the card publisher."""
        if scope is PollScope.NETWORK:
            # Aliases resolved against the author's guild would leave every other
            # server's card with nothing to react to.
            menu = replace(menu, aliases=tuple(replace(alias, guild_id=None) for alias in menu.aliases))
            # One server's roles mean nothing in the others.
            role_weights = ()
        self._require_access(channel, by_reaction=visibility is VoteVisibility.VISIBLE_LIVE)
        if announcement.channel_id is not None:
            author_id = actor.require_user().discord_user_id
            if author_id is None:
                raise AuthorizationError
            await self._require_announcement_channel(channel.guild, author_id, announcement.channel_id)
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
            announcement=announcement,
            description=description,
            starts=starts,
            replace_schedule=replace_schedule,
        )
        if starts is None:
            await self._bot.refresh_posts("vote_session", str(session_id))
        return session_id

    async def publish_due(self, context: ActingContext) -> None:
        if not self._bot.is_ready():
            return
        app = self._bot.open(context)
        for draft in await app.votes.due_polls():
            try:
                session_id = await self._open_schedule(context, draft)
            except Exception as error:
                transient = not isinstance(
                    error, (AuthorizationError, InvalidVoteConfigurationError, discord.NotFound, discord.Forbidden)
                )
                logger.exception("Could not open scheduled poll %s", draft.id)
                if await app.votes.publication_failed(draft, transient=transient):
                    try:
                        user = await self._bot.fetch_user(draft.discord_id)
                        await user.send(
                            f"I couldn't open scheduled poll #{draft.id}. Check /polls in the original server to reschedule it."
                        )
                    except discord.HTTPException:
                        logger.warning("Could not notify author of scheduled poll %s", draft.id)
            else:
                await self._bot.refresh_posts("vote_session", str(session_id))

    async def _open_schedule(self, context: ActingContext, draft: ScheduledPoll) -> int:
        channel = await self._bot.fetch_channel(draft.channel_id)
        if not isinstance(channel, GuildMessageable) or channel.guild.id != draft.guild_id:
            raise AuthorizationError
        member = await channel.guild.fetch_member(draft.discord_id)
        account = await self._bot.open(context).accounts.account_id_for_identity(
            IdentityProvider.DISCORD, str(member.id)
        )
        if account != draft.account_id or not channel.permissions_for(member).view_channel:
            raise AuthorizationError
        if (
            isinstance(channel, discord.Thread)
            and channel.is_private()
            and not channel.permissions_for(member).manage_threads
        ):
            await channel.fetch_member(member.id)
        actor = await self._bot.actors.resolve(member, account_id=account)
        settings = draft.settings
        if any(not emoji_is_usable(self._bot, alias.emoji) for alias in settings.menu.aliases):
            raise InvalidVoteConfigurationError
        self._require_access(channel, by_reaction=settings.visibility is VoteVisibility.VISIBLE_LIVE)
        if settings.announcement.channel_id is not None:
            await self._require_announcement_channel(channel.guild, member.id, settings.announcement.channel_id)
        # Re-evaluate the author's grants in the transaction consuming the draft.
        votes = self._bot.open(ActingContext(context.operator, actor)).votes
        return await votes.create_generic_poll(
            question=settings.question,
            description=settings.description,
            menu=settings.menu,
            visibility=settings.visibility,
            duration_seconds=settings.duration_seconds,
            scope=settings.scope,
            guild_id=draft.guild_id if settings.scope is PollScope.GUILD else None,
            publication_channel_id=draft.channel_id,
            role_weights=settings.role_weights,
            multiple_choice=settings.multiple_choice,
            winner_count=settings.winner_count,
            announcement=settings.announcement,
            replace_schedule=draft.id,
        )

    async def _require_announcement_channel(self, guild: discord.Guild, author_id: int, channel_id: int) -> None:
        """Refuse a result channel the author could not post in themselves, or where the bot cannot."""
        try:
            channel = guild.get_channel_or_thread(channel_id) or await guild.fetch_channel(channel_id)
            member = guild.get_member(author_id) or await guild.fetch_member(author_id)
            if isinstance(channel, discord.Thread) and channel.is_private():
                await channel.fetch_member(author_id)
        except (discord.NotFound, discord.Forbidden) as error:
            raise InvalidVoteConfigurationError(_ANNOUNCEMENT_CHANNEL_UNAVAILABLE) from error
        if not isinstance(channel, GuildMessageable):
            raise InvalidVoteConfigurationError(_ANNOUNCEMENT_CHANNEL_UNAVAILABLE)
        permissions = channel.permissions_for(member)
        may_send = (
            permissions.send_messages_in_threads if isinstance(channel, discord.Thread) else permissions.send_messages
        )
        if not (permissions.view_channel and may_send):
            raise InvalidVoteConfigurationError(_ANNOUNCEMENT_CHANNEL_UNAVAILABLE)
        self._require_access(channel, by_reaction=False)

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
                tr(t"poll-channel-permissions = I need the following permissions to run this poll: {missing}.")
            )
