"""The /recount command, which repairs counts that missed reactions while the bot was offline.

Reactions on vote cards and starboard source messages normally reach the database as live
events. One added while the bot was offline is never delivered, so its vote or star is missing
until someone recounts. A recount reads every reacting user from Discord, which can take many
requests, so the bot never does it on its own (apart from a poll's final recount before it
closes) and this command is limited in two ways:

- One recount of a given vote session or source message runs at a time.
- Each guild may start one recount every `GUILD_COOLDOWN_SECONDS`.
"""

import re
import time
from collections.abc import Awaitable, Callable, Sequence
from functools import partial
from math import ceil
from typing import TYPE_CHECKING, Self

import discord
from discord import app_commands

import squid_ui as ui
import squid_ui.ext.discord as sd
from squid.bot.actors import invocation_context
from squid.bot.message_actions import MessageAction
from squid.bot.recount.spec import extension
from squid.bot.routes import AppNode, AppRequest
from squid.bot.starboard.mirrors import mirrored_origin
from squid.bot.starboard.spec import StarboardRecount
from squid.bot.starboard.spec import extension as starboard_extension
from squid.bot.ui import text_node
from squid.bot.utils.permissions import allows, enforce
from squid.bot.voting.spec import VoteRecount
from squid.bot.voting.spec import extension as voting_extension
from squid.core.actors import current_acting_context
from squid.core.i18n import tr
from squid.core.permissions.domain.catalogue import STARBOARD_BOARD_RECOUNT
from squid_i18n import md_tr
from squid_ui.content.text import Text
from squid_ui.ext.discord import Cog, CommandResult, Option, PressEvent, Request

if TYPE_CHECKING:
    import squid.bot.app
    from squid.bot.app import RedstoneSquid

GUILD_COOLDOWN_SECONDS = 30.0
"""How long a guild waits after starting a recount before it may start another."""

_MESSAGE_LINK = re.compile(
    r"https://(?:(?:ptb|canary)\.)?discord(?:app)?\.com/channels/(?P<guild>\d+)/(?P<channel>\d+)/(?P<message>\d+)"
)


class RecountCog[BotT: squid.bot.app.RedstoneSquid](Cog[BotT]):
    """Recount the reactions on one vote card or starboard source message."""

    def __init__(self, bot: BotT, *, votes: VoteRecount, starboards: StarboardRecount) -> None:
        super().__init__(bot)
        self._votes = votes
        self._starboards = starboards
        self._last_started: dict[int, float] = {}
        """When each guild last started a recount, in `time.monotonic` seconds."""
        self._origins_in_progress: set[int] = set()

    @sd.command(
        name=tr(t"command-recount-name = recount"),
        defer="private",
        description=tr(t"command-recount-help = Count the reactions on a vote or starboard message again."),
        options={
            "message": Option(
                name=tr(t"command-recount-message-name = message"),
                description=tr(
                    t"command-recount-message-help = Link to a vote card, a starboard post, or the message it shows"
                ),
            )
        },
    )
    @app_commands.guild_only()
    async def recount(self, request: Request[Self, BotT], message: str) -> CommandResult:
        """Count the reactions on a vote or starboard message again."""
        return await self._recount(request, message)

    async def _recount(self, request: AppRequest, message: str) -> AppNode:
        guild = request.guild
        assert guild is not None

        async def authorize_starboard() -> None:
            await enforce(request, STARBOARD_BOARD_RECOUNT)

        actor = await request.client.actors.resolve(request)
        with current_acting_context.set(invocation_context().with_actor(actor)):
            return text_node(await self.recount_link(guild.id, message, authorize_starboard=authorize_starboard))

    async def message_actions(self, request: AppRequest, message: discord.Message) -> Sequence[MessageAction]:
        """Offer a recount on open votes that take reactions, and on starboard messages to staff."""
        if not await self._can_recount(request, message):
            return ()
        label = tr(t"command-recount-context = Recount reactions")
        return (ui.action(label, partial(self._recount_pressed, message), key="recount"),)

    async def _can_recount(self, request: AppRequest, message: discord.Message) -> bool:
        application = self.bot.current_application()
        snapshot = await application.votes.get_session_for_message(message.id)
        if snapshot is not None:
            return snapshot.is_open and snapshot.uses_reactions
        if message.guild is None or not await allows(request, STARBOARD_BOARD_RECOUNT):
            return False
        relevant = await application.starboards.relevant_emojis(message.guild.id)
        return (
            any(str(reaction.emoji) in relevant for reaction in message.reactions)
            or await mirrored_origin(application, message.id) is not None
        )

    async def _recount_pressed(self, message: discord.Message, event: PressEvent[RedstoneSquid]) -> None:
        await event.context.respond(await self._recount(event.context, message.jump_url), audience="personal")

    async def recount_link(
        self, guild_id: int, link: str, *, authorize_starboard: Callable[[], Awaitable[None]]
    ) -> Text:
        """Recount the message a link points at and describe the outcome to the requester.

        Anyone may recount a vote card. A starboard recount calls `authorize_starboard`
        first, which raises if the requester may not recount starboards.
        """
        match = _MESSAGE_LINK.fullmatch(link.strip())
        if match is None or int(match["guild"]) != guild_id:
            return tr(t"bot-recount-give-a-link-to-a-message-in = Give a link to a message in this server.")
        channel_id, message_id = int(match["channel"]), int(match["message"])

        linked = await self.bot.get_or_fetch_message(channel_id, message_id)
        if linked is None or linked.guild is None or linked.guild.id != guild_id:
            return tr(t"bot-recount-i-cannot-read-that-message = I cannot read that message.")

        # A vote card, recognized by its session.
        snapshot = await self.bot.current_application().votes.get_session_for_message(message_id)
        if snapshot is not None:
            if not snapshot.is_open:
                return tr(t"bot-recount-that-vote-is-already-closed = That vote is already closed.")
            if not snapshot.uses_reactions:
                return tr(
                    t"recount-votes-by-button = Votes in this poll are cast with buttons, so there is nothing to recount."
                )
            if self._votes.is_recounting(snapshot.id):
                return tr(t"bot-recount-that-vote-is-already-being-recounted = That vote is already being recounted.")
            if (wait := self._start(guild_id)) is not None:
                return _cooldown(wait)
            changed, incomplete = await self._votes.recount(snapshot.id)
            if incomplete:
                return tr(
                    t"recount-votes-incomplete = Some votes could not be checked, so the count may be incomplete. "
                    t"Try again later."
                )
            return (
                tr(t"bot-recount-votes-recounted = Votes recounted.")
                if changed
                else tr(t"recount-votes-already-current = Votes recounted; nothing had been missed.")
            )

        # A starboard post or the source message it mirrors.
        await authorize_starboard()
        mirrored = await mirrored_origin(self.bot.current_application(), message_id)
        origin_channel_id, origin_id = (
            (channel_id, message_id) if mirrored is None else (mirrored.channel_id, mirrored.id)
        )
        origin = (
            linked if origin_id == message_id else await self.bot.get_or_fetch_message(origin_channel_id, origin_id)
        )
        if origin is None or origin.guild is None or origin.guild.id != guild_id:
            return tr(t"bot-recount-i-cannot-read-that-message = I cannot read that message.")
        if origin_id in self._origins_in_progress:
            return tr(t"recount-already-running = That message is already being recounted.")
        if (wait := self._start(guild_id)) is not None:
            return _cooldown(wait)
        self._origins_in_progress.add(origin_id)
        try:
            keys = await self._starboards(origin)
        finally:
            self._origins_in_progress.discard(origin_id)
        if not keys:
            return tr(t"recount-message-has-no-starboard = No starboard counts reactions on that message.")
        return tr(t"bot-recount-starboard-reactions-recounted = Starboard reactions recounted.")

    def _start(self, guild_id: int) -> float | None:
        """Record that a guild starts a recount, or return the seconds it must still wait."""
        now = time.monotonic()
        last = self._last_started.get(guild_id)
        if last is not None and now - last < GUILD_COOLDOWN_SECONDS:
            return GUILD_COOLDOWN_SECONDS - (now - last)
        self._last_started[guild_id] = now
        return None


def _cooldown(seconds: float) -> Text:
    whole = max(1, ceil(seconds))
    return md_tr(
        t"recount-server-rate-limited = This server ran a recount recently. Try again in {whole} seconds.",
    )


async def setup(bot: squid.bot.app.RedstoneSquid) -> None:
    ctx = bot.extension_manager.setup_context(extension)
    await bot.add_cog(
        RecountCog(
            bot, votes=ctx.require(voting_extension).recount, starboards=ctx.require(starboard_extension).recount
        )
    )
