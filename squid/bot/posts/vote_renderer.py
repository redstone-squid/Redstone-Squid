"""Deciding where a vote session's cards live and what they say."""

import logging
from collections.abc import Sequence
from typing import TYPE_CHECKING, final, override

import discord

import squid_ui as sl
import squid_ui.ext.discord as sd
from squid.bot.catalogue.build_label import build_label
from squid.bot.i18n import publication_localization
from squid.bot.posts.renderer import DesiredPost, PostRenderer
from squid.bot.submission.build_card import render_build_card
from squid.bot.voting.rendering import render_build_edit, render_build_review, render_delete_log, render_generic_poll
from squid.core.accounts.domain import IdentityProvider
from squid.core.concurrency import DISCORD_FANOUT_LIMIT, TaskFailure, settle_all
from squid.core.i18n import tr
from squid.core.posts.domain import ResourceKind
from squid.core.voting.domain import (
    BuildEditVoteTarget,
    BuildVoteTarget,
    DeleteLogVoteTarget,
    PollScope,
    Voter,
    VoteSessionSnapshot,
)
from squid_i18n import Localization, localization_scope
from squid_ui.ext.discord.target_types import ComponentsV2Target

if TYPE_CHECKING:
    import squid.bot.app

logger = logging.getLogger(__name__)


@final
class VoteSessionRenderer[BotT: squid.bot.app.RedstoneSquid](PostRenderer):
    """Keep a vote session's cards current wherever they were published.

    While open, build reviews and network polls request cards in configured vote
    channels as well as their existing locations. Guild polls and delete-log votes
    stay in the channels where they were explicitly published. Closed sessions
    update their existing cards without adding new destinations.
    """

    resource_kind: ResourceKind = "vote_session"
    repost_if_deleted: bool = False
    """Someone removing a vote card ends the vote's visibility on purpose."""

    def __init__(self, bot: BotT) -> None:
        self.bot = bot

    @override
    async def desired(self, resource_key: str) -> Sequence[DesiredPost] | None:
        snapshot = await self.bot.current_application().votes.get_session(int(resource_key))
        if snapshot is None:
            return None
        if snapshot.kind in {"build", "build_edit"}:
            return await self._build_review(snapshot)
        if snapshot.kind == "delete_log":
            return await self._delete_log(snapshot)
        return await self._generic_poll(snapshot)

    @override
    async def after_send(self, resource_key: str, message: discord.Message) -> None:
        """Seed the reactions the session is voted on with."""
        snapshot = await self.bot.current_application().votes.get_session(int(resource_key))
        if snapshot is None or not snapshot.is_open:
            return
        guild_id = message.guild.id if message.guild is not None else 0
        # Attempt every option even if one reaction fails, then report the failures.
        outcomes = await settle_all(
            [_add_reaction(message, alias.emoji) for alias in snapshot.menu.aliases_for_guild(guild_id)],
            limit=DISCORD_FANOUT_LIMIT,
        )
        forbidden = sum(
            1
            for outcome in outcomes
            if isinstance(outcome, TaskFailure) and isinstance(outcome.error, discord.Forbidden)
        )
        if forbidden:
            logger.debug("Missing permission to add %s vote reaction(s)", forbidden)
        for outcome in outcomes:
            if isinstance(outcome, TaskFailure) and not isinstance(outcome.error, discord.Forbidden):
                logger.warning("Failed to add a vote reaction", exc_info=outcome.error)

    async def _build_review(self, snapshot: VoteSessionSnapshot) -> Sequence[DesiredPost]:
        target = snapshot.target
        if not isinstance(target, BuildVoteTarget | BuildEditVoteTarget):
            logger.warning("A build review session has no build", extra={"squid.vote_session.id": snapshot.id})
            return ()
        application = self.bot.current_application()
        build = await application.build_queries.get(target.build_id)
        if build is None:
            return ()

        channels = await self._published_channels(snapshot)
        if snapshot.status == "open":
            # Fill guilds that have a vote channel but no card yet, which is what makes
            # a retried or partially delivered submission complete itself.
            channels.update(
                await self.bot.current_application().settings.publication_channels(
                    (guild.id for guild in self.bot.guilds), "Vote"
                )
            )

        cards: dict[Localization, sl.LayoutNode[ComponentsV2Target, sd.Request]] = {}
        posts: list[DesiredPost] = []
        for channel_id, guild_id in channels.items():
            localization = await publication_localization(self.bot, guild_id)
            with localization_scope(localization):
                if localization not in cards:
                    if isinstance(target, BuildEditVoteTarget):
                        card = render_build_edit(build, target)
                    elif target.reviewed_revision is not None and target.reviewed_revision != build.revision:
                        # The build changed after review began, which closes this vote; its card stops
                        # describing a revision nobody can see any more.
                        card = sl.section(
                            sl.paragraph(sl.md(t"**{build_label(build)}**")),
                            sl.note(
                                tr(
                                    t"build-review-superseded = The build changed after this review started, so the vote was closed."
                                )
                            ),
                            accent=None,
                        )
                    else:
                        card = await render_build_card(
                            build,
                            self.bot.media_previews,
                            schematic_summaries=application.schematic_summaries,
                            published_media=application.published_build_media,
                        )
                    cards[localization] = card
                # Rendered per post: the guild decides which emoji the instructions name.
                posts.append(
                    DesiredPost(
                        channel_id=channel_id,
                        guild_id=guild_id,
                        surface="build_review",
                        payload=render_build_review(
                            cards[localization],
                            snapshot,
                            guild_id,
                            f"{self.bot.notification_site_url}/submissions/{target.submission_id}?review_session_id={snapshot.id}"
                            if target.submission_id and self.bot.notification_site_url
                            else None,
                        ),
                    )
                )
        return posts

    async def _delete_log(self, snapshot: VoteSessionSnapshot) -> Sequence[DesiredPost]:
        target = snapshot.target
        content = ""
        if isinstance(target, DeleteLogVoteTarget):
            message = await self.bot.fetch_stored_message(target.channel_id, target.message_id)
            if message is not None:
                content = message.content
            else:
                # Deleted or unreadable: show what was stored, so voters still see what they judge.
                stored = await self.bot.current_application().messages.get(target.message_id)
                content = (stored.content if stored is not None else None) or ""
        channels = await self._published_channels(snapshot)
        if isinstance(target, DeleteLogVoteTarget) and snapshot.is_open:
            channels[target.channel_id] = target.server_id
        posts: list[DesiredPost] = []
        for channel_id, guild_id in channels.items():
            localization = await publication_localization(self.bot, guild_id)
            with localization_scope(localization):
                payload = render_delete_log(snapshot, content)
            posts.append(DesiredPost(channel_id=channel_id, guild_id=guild_id, surface="vote_card", payload=payload))
        return posts

    async def _generic_poll(self, snapshot: VoteSessionSnapshot) -> Sequence[DesiredPost]:
        if snapshot.poll is None:
            return ()
        voter_ids = await self._voter_discord_ids(snapshot)
        channels = await self._published_channels(snapshot)
        if (
            snapshot.is_open
            and snapshot.poll.publication_channel_id is not None
            and snapshot.poll.publication_guild_id is not None
        ):
            channels[snapshot.poll.publication_channel_id] = snapshot.poll.publication_guild_id
        if snapshot.poll.scope is PollScope.NETWORK and snapshot.status == "open":
            # Same fill as a build review: a guild that gains a vote channel mid-poll
            # still gets a card, and a delivery that failed is retried.
            channels.update(
                await self.bot.current_application().settings.publication_channels(
                    (guild.id for guild in self.bot.guilds), "Vote"
                )
            )
        posts: list[DesiredPost] = []
        for channel_id, guild_id in channels.items():
            localization = await publication_localization(self.bot, guild_id)
            with localization_scope(localization):
                payload = render_generic_poll(snapshot, voter_ids)
            posts.append(DesiredPost(channel_id=channel_id, guild_id=guild_id, surface="vote_card", payload=payload))
        return posts

    async def _voter_discord_ids(self, snapshot: VoteSessionSnapshot) -> dict[Voter, int]:
        """Snowflakes to mention this poll's voters by, only when the card shows them."""
        poll = snapshot.poll
        if poll is None or poll.visibility != "visible_live":
            return {}
        resolved = {
            selection.voter: selection.voter.discord_user_id
            for selection in snapshot.selections
            if selection.voter.discord_user_id is not None
        }
        account_ids = [selection.voter.account_id for selection in snapshot.selections]
        accounts = await self.bot.current_application().accounts.get_accounts(
            [item for item in account_ids if item is not None]
        )
        for account_id, account in accounts.items():
            identity = account.most_recent_identity_for(IdentityProvider.DISCORD)
            if identity is not None and identity.discord_id is not None:
                resolved[Voter.account(account_id)] = identity.discord_id
        return resolved

    async def _published_channels(self, snapshot: VoteSessionSnapshot) -> dict[int, int]:
        """Channels this session already has live posts in, mapped to their guild."""
        posts = await self.bot.current_application().posts.list_for_resource("vote_session", str(snapshot.id))
        live = {post.channel_id for post in posts if post.is_live}
        return {message.channel_id: message.guild_id for message in snapshot.messages if message.channel_id in live}


def _add_reaction(message: discord.Message, emoji: str):
    async def add() -> None:
        await message.add_reaction(emoji)

    return add
