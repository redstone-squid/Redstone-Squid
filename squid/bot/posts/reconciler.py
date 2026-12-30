"""Reconcile recorded Discord posts with the content and destinations a renderer requests.

A resource is the application entity being shown, such as a build, voting session, or starboard
entry. Its renderer reads the current state and describes the posts it should have in each channel.
PostReconciler compares that answer with the post registry, then sends, edits, or removes messages.
Each claimed queue generation renders current state. Before sending, the worker records a
send ID and puts it on the first component discord.py can read back. On restart it can recognize and adopt
a message accepted by Discord even when the response or database commit was lost.
"""

import contextlib
import logging
from collections.abc import Sequence
from functools import partial
from typing import TYPE_CHECKING

import discord

import squid_ui.ext.discord as sd
from squid.bot._types import GuildMessageable
from squid.bot.message_adapter import to_message_snapshot
from squid.bot.posts.renderer import DesiredPost, KeptPost, PostRenderer
from squid.core.catalogue.domain.baseline import display_baseline
from squid.core.concurrency import DISCORD_FANOUT_LIMIT, TaskFailure, run_all, settle_all
from squid.core.posts.domain import ResourceKind
from squid.core.posts.models import DiscordPost, DiscordPostSend
from squid_ui.ext.discord.delivery import send_to
from squid_ui.ext.discord.native_items import Collapsible

if TYPE_CHECKING:
    import squid.bot.app

logger = logging.getLogger(__name__)


class PostReconciler[BotT: squid.bot.app.RedstoneSquid]:
    """Diff the posts a resource wants against the posts it has."""

    def __init__(self, bot: BotT, renderers: Sequence[PostRenderer]) -> None:
        self.bot = bot
        self._renderers = {renderer.resource_kind: renderer for renderer in renderers}

    async def reconcile(self, resource_kind: ResourceKind, resource_key: str, generation: int) -> None:
        """Apply one renderer snapshot using `generation` to skip already-current edits.

        Access failures on tracked messages propagate so the queue can retry them.
        """
        renderer = self._renderers.get(resource_kind)
        if renderer is None:
            logger.warning("No renderer is registered for %s posts", resource_kind)
            return
        application = self.bot.current_application()
        absent = []
        for send in await application.posts.unfinished_sends(resource_kind, resource_key):
            message = await self._find_sent_message(send)
            if message is None:
                absent.append(send)
            else:
                await renderer.after_send(resource_key, message)
                await application.posts.finish_send(send, to_message_snapshot(message))
        existing = await application.posts.list_for_resource(resource_kind, resource_key)
        live = {post.channel_id: post for post in existing if post.is_live}
        if resource_kind in {"build", "vote_session"}:
            baseline = await application.settings.published_baseline()
            with display_baseline.set(baseline):
                desired = await renderer.desired(resource_key, live.keys())
        else:
            desired = await renderer.desired(resource_key, live.keys())

        if desired is None:
            for send in absent:
                await application.posts.finish_send(send, None)
            await self._remove_all(existing)
            return
        wanted_channels = {post.channel_id for post in desired}
        desired = [post for post in desired if not isinstance(post, KeptPost)]
        suppressed = {post.channel_id for post in existing if not post.is_live}

        # Edits only read the shared layout. Finish them before sending new posts,
        # since each send temporarily writes a recovery marker into that layout.
        edits = {
            want.channel_id: partial(self._edit, post, want, generation)
            for want in desired
            if (post := live.get(want.channel_id)) is not None and post.applied_revision < generation
        }
        outcomes = await settle_all(edits.values(), limit=DISCORD_FANOUT_LIMIT)
        edited = dict(zip(edits, outcomes, strict=True))
        for want in desired:
            post = live.get(want.channel_id)
            if post is not None:
                result = edited.get(want.channel_id)
                if isinstance(result, TaskFailure):
                    raise result.error
                if result is None or result.value:
                    continue
            # No live post was recorded, or editing could not fetch its message.
            # The renderer decides whether a previously recorded post may be replaced.
            was_removed = post is not None or want.channel_id in suppressed
            if was_removed and not renderer.repost_if_deleted:
                # Preserve suppression for surfaces where deletion ends publication.
                continue
            await self._send(renderer, resource_kind, resource_key, want, generation)

        # Retried sends have consumed their markers. Release the rest, including
        # destinations that disappeared while the earlier request was outstanding.
        for send in absent:
            await application.posts.finish_send(send, None)
        # Remove live posts from destinations the renderer no longer requests.
        await self._remove_all([post for channel_id, post in live.items() if channel_id not in wanted_channels])

    async def _send(
        self,
        renderer: PostRenderer,
        resource_kind: ResourceKind,
        resource_key: str,
        want: DesiredPost,
        generation: int,
    ) -> None:
        channel = await self.bot.get_or_fetch_messageable_channel(want.channel_id, raise_if_forbidden=True)
        if channel is None:
            return
        posts = self.bot.current_application().posts
        # discord.py drops collapsibles when it reads the message back, so one cannot carry the marker.
        root = next(item for item in want.payload.layout.children if not isinstance(item, Collapsible))
        send = await posts.start_send(
            resource_kind=resource_kind,
            resource_key=resource_key,
            channel_id=want.channel_id,
            surface=want.surface,
            generation=generation,
        )
        # Renderers may reuse the layout in several channels. Each external send owns its marker.
        original_id = root.id
        root.id = send.id
        try:
            result = await send_to(channel, allowed_mentions=want.allowed_mentions, nonce=f"squid-post-{send.id}")(
                want.payload
            )
        except discord.Forbidden:
            if not isinstance(channel, discord.DMChannel):
                raise
            # Only the recipient can start accepting direct messages, so retrying is pointless.
            logger.info("%s %s could not be sent by direct message", resource_kind, resource_key)
            await posts.finish_send(send, None)
            return
        finally:
            root.id = original_id
        message = result.message
        if message is None:
            detail = "channel post delivery returned no message"
            raise RuntimeError(detail)
        await renderer.after_send(resource_key, message)
        await posts.finish_send(send, to_message_snapshot(message))

    async def _find_sent_message(self, send: DiscordPostSend) -> discord.Message | None:
        channel = await self.bot.get_or_fetch_messageable_channel(send.channel_id, raise_if_forbidden=True)
        if channel is None:
            return None
        if self.bot.user is None:
            msg = f"Cannot verify pending Discord post {send.id} in channel {send.channel_id}"
            raise RuntimeError(msg)
        if isinstance(channel, GuildMessageable):
            permissions = channel.permissions_for(channel.guild.me)
            if not (permissions.view_channel and permissions.read_message_history):
                msg = f"Cannot read channel history to verify pending Discord post {send.id}"
                raise RuntimeError(msg)
        # The worker bounds each attempt to four minutes. Search the original send
        # window even after an extended outage, allowing for clock skew at either end.
        with contextlib.suppress(discord.NotFound):
            async for message in channel.history(
                limit=None,
                oldest_first=True,
                after=send.started_at.subtract(minutes=1).to_stdlib(),
                before=send.started_at.add(minutes=5).to_stdlib(),
            ):
                if (
                    message.author.id == self.bot.user.id
                    and message.components
                    and message.components[0].to_dict().get("id") == send.id
                ):
                    return message
        return None

    async def _edit(self, post: DiscordPost, want: DesiredPost, generation: int) -> bool:
        """Update a stale post, returning False if its message is gone."""
        message = await self._fetch(post)
        if message is None:
            return False
        await sd.delivery.edit_to(message)(want.payload)
        await self.bot.current_application().posts.mark_rendered(post.message_id, generation)
        return True

    async def _remove_all(self, posts: Sequence[DiscordPost]) -> None:
        await run_all([partial(self._remove, post) for post in posts], limit=DISCORD_FANOUT_LIMIT)

    async def _remove(self, post: DiscordPost) -> None:
        message = await self._fetch(post)
        if message is not None:
            # Already gone is the expected state on a retry.
            with contextlib.suppress(discord.NotFound):
                await message.delete()
        await self.bot.current_application().posts.forget(post.message_id)

    async def _fetch(self, post: DiscordPost) -> discord.Message | None:
        """Suppress confirmed deletions and keep inaccessible posts available for retry."""
        lookup = await self.bot.lookup_message(post.channel_id, post.message_id)
        message = lookup.require_known(post.channel_id, post.message_id)
        if message is None:
            application = self.bot.current_application()
            await application.posts.suppress(post.message_id)
            await application.messages.mark_deleted(post.message_id)
        return message
