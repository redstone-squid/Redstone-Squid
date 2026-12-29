"""Deciding where a vote session's cards live and what they say."""

import logging
from collections.abc import Sequence, Set
from typing import TYPE_CHECKING, cast, final, override

import discord

import squid_ui as ui
from squid.bot.catalogue.build_label import build_reference
from squid.bot.i18n import publication_localization
from squid.bot.posts.renderer import DesiredPost, PostRenderer
from squid.bot.submission.build_card import render_build_card
from squid.bot.voting.rendering import (
    render_build_edit,
    render_build_review,
    render_delete_log,
    render_generic_poll,
    render_poll_result,
)
from squid.core.accounts.domain import IdentityProvider
from squid.core.builds.domain.credits import read_credits
from squid.core.concurrency import DISCORD_FANOUT_LIMIT, TaskFailure, settle_all
from squid.core.errors import JSONValue
from squid.core.i18n import tr
from squid.core.posts.domain import ResourceKind
from squid.core.voting.domain import (
    BuildEditVoteTarget,
    BuildVoteTarget,
    DeleteLogVoteTarget,
    PollScope,
    Voter,
    VoteSessionSnapshot,
    VoteStatus,
)
from squid_i18n import Localization, localization_scope
from squid_ui.ext.discord import Request
from squid_ui.ext.discord.messages.payload import MessagePayload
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
    async def desired(self, resource_key: str, live_channels: Set[int]) -> Sequence[DesiredPost] | None:
        snapshot = await self.bot.current_application().votes.get_session(int(resource_key))
        if snapshot is None:
            return None
        channels = {
            message.channel_id: message.guild_id for message in snapshot.messages if message.channel_id in live_channels
        }
        if not channels and not snapshot.is_open:
            return ()
        if snapshot.kind in {"build", "build_edit"}:
            return await self._build_review(snapshot, channels)
        if snapshot.kind == "delete_log":
            return await self._delete_log(snapshot, channels)
        return await self._generic_poll(snapshot, channels)

    @override
    async def after_send(self, resource_key: str, message: discord.Message) -> None:
        """Seed the reactions the session is voted on with, if it takes any."""
        snapshot = await self.bot.current_application().votes.get_session(int(resource_key))
        if snapshot is None or not snapshot.is_open or not snapshot.uses_reactions:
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

    async def _nominations(self, target: BuildEditVoteTarget) -> list[tuple[str, str]]:
        """The credits a proposed edit would link to an account, each with that account's public name."""
        credits = next((after for field, _, after in target.changes if field == "credits"), [])
        accounts = self.bot.current_application().accounts
        nominations: list[tuple[str, str]] = []
        for credit in read_credits(cast(JSONValue, credits)):
            if (public_id := credit.proposed_account_id) is not None:
                profile = await accounts.get_public_profile(public_id)
                nominations.append((credit.name, (profile and profile.name) or str(public_id)))
        return nominations

    async def _build_review(self, snapshot: VoteSessionSnapshot, channels: dict[int, int]) -> Sequence[DesiredPost]:
        target = snapshot.target
        if not isinstance(target, BuildVoteTarget | BuildEditVoteTarget):
            logger.warning("A build review session has no build", extra={"squid.vote_session.id": snapshot.id})
            return ()
        application = self.bot.current_application()
        build = await application.build_queries.get(target.build_id)
        if build is None:
            return ()

        destinations = await application.settings.publication_channels(
            (guild.id for guild in self.bot.guilds) if snapshot.is_open else (), "Vote", existing=channels
        )

        cards: dict[Localization, ui.LayoutNode[ComponentsV2Target, Request]] = {}
        payloads: dict[tuple[Localization, tuple[tuple[str, str], ...]], MessagePayload] = {}
        submission_url = (
            f"{self.bot.notification_site_url}/submissions/{target.submission_id}?review_session_id={snapshot.id}"
            if target.submission_id and self.bot.notification_site_url
            else None
        )
        nominations = await self._nominations(target) if isinstance(target, BuildEditVoteTarget) else ()
        posts: list[DesiredPost] = []
        for channel_id, (guild_id, locale) in destinations.items():
            localization = publication_localization(self.bot, guild_id, locale)
            with localization_scope(localization):
                if localization not in cards:
                    if isinstance(target, BuildEditVoteTarget):
                        card = render_build_edit(build, target, nominations)
                    elif target.reviewed_revision is not None and target.reviewed_revision != build.revision:
                        # The build changed after review began, which closes this vote; its card stops
                        # describing a revision nobody can see any more.
                        card = ui.section(
                            ui.paragraph(ui.md(t"**{build_reference(build)}**")),
                            ui.note(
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
                # Only open cards name the destination guild's vote emoji.
                aliases = (
                    ()
                    if snapshot.status is VoteStatus.CLOSED
                    else tuple((alias.option_id, alias.emoji) for alias in snapshot.menu.aliases_for_guild(guild_id))
                )
                key = (localization, aliases)
                if key not in payloads:
                    payloads[key] = render_build_review(cards[localization], snapshot, guild_id, submission_url)
            posts.append(
                DesiredPost(channel_id=channel_id, guild_id=guild_id, surface="build_review", payload=payloads[key])
            )
        return posts

    async def _delete_log(self, snapshot: VoteSessionSnapshot, channels: dict[int, int]) -> Sequence[DesiredPost]:
        target = snapshot.target
        if isinstance(target, DeleteLogVoteTarget) and snapshot.is_open:
            channels[target.channel_id] = target.server_id
        if not channels:
            return ()
        content = ""
        if isinstance(target, DeleteLogVoteTarget):
            message = await self.bot.fetch_stored_message(target.channel_id, target.message_id)
            if message is not None:
                content = message.content
            else:
                # Deleted or unreadable: show what was stored, so voters still see what they judge.
                stored = await self.bot.current_application().messages.get(target.message_id)
                content = (stored.content if stored is not None else None) or ""
        destinations = await self.bot.current_application().settings.publication_channels((), "Vote", existing=channels)
        posts: list[DesiredPost] = []
        for channel_id, (guild_id, locale) in destinations.items():
            localization = publication_localization(self.bot, guild_id, locale)
            with localization_scope(localization):
                payload = render_delete_log(snapshot, content)
            posts.append(DesiredPost(channel_id=channel_id, guild_id=guild_id, surface="vote_card", payload=payload))
        return posts

    async def _generic_poll(self, snapshot: VoteSessionSnapshot, channels: dict[int, int]) -> Sequence[DesiredPost]:
        if snapshot.poll is None:
            return ()
        if (
            snapshot.is_open
            and snapshot.poll.publication_channel_id is not None
            and snapshot.poll.publication_guild_id is not None
        ):
            channels[snapshot.poll.publication_channel_id] = snapshot.poll.publication_guild_id
        network = snapshot.poll.scope is PollScope.NETWORK and snapshot.is_open
        destinations = await self.bot.current_application().settings.publication_channels(
            (guild.id for guild in self.bot.guilds) if network else (), "Vote", existing=channels
        )
        if not destinations:
            return ()
        discord_ids = await self._poll_discord_ids(snapshot)
        site = self.bot.notification_site_url if snapshot.poll.scope is PollScope.NETWORK else None
        poll_url = f"{site}/polls/{snapshot.id}" if site else None
        payloads: dict[Localization, MessagePayload] = {}
        posts: list[DesiredPost] = []
        for channel_id, (guild_id, locale) in destinations.items():
            localization = publication_localization(self.bot, guild_id, locale)
            if localization not in payloads:
                with localization_scope(localization):
                    payloads[localization] = render_generic_poll(snapshot, discord_ids, poll_url)
            posts.append(
                DesiredPost(
                    channel_id=channel_id, guild_id=guild_id, surface="vote_card", payload=payloads[localization]
                )
            )
        return posts

    async def _poll_discord_ids(self, snapshot: VoteSessionSnapshot) -> dict[Voter, int]:
        """Snowflakes to mention the poll's author by, and its voters when the card shows them."""
        resolved: dict[Voter, int] = {}
        account_ids = {snapshot.author_account_id}
        if not snapshot.is_anonymous and snapshot.status in {VoteStatus.OPEN, VoteStatus.CLOSED}:
            for selection in snapshot.selections:
                voter = selection.voter
                if voter.discord_user_id is not None:
                    resolved[voter] = voter.discord_user_id
                elif voter.account_id is not None:
                    account_ids.add(voter.account_id)
        accounts = await self.bot.current_application().accounts.get_accounts(tuple(account_ids))
        for account_id, account in accounts.items():
            identity = account.most_recent_identity_for(IdentityProvider.DISCORD)
            if identity is not None and identity.discord_id is not None:
                resolved[Voter.account(account_id)] = identity.discord_id
        return resolved


@final
class PollResultRenderer[BotT: squid.bot.app.RedstoneSquid](PostRenderer):
    """Announce a closed poll's result in the channels that hold its card.

    Editing the card notifies nobody, and by then it has usually scrolled away.
    """

    resource_kind: ResourceKind = "poll_result"
    repost_if_deleted: bool = False

    def __init__(self, bot: BotT) -> None:
        self.bot = bot

    @override
    async def desired(self, resource_key: str, live_channels: Set[int]) -> Sequence[DesiredPost] | None:
        application = self.bot.current_application()
        snapshot = await application.votes.get_session(int(resource_key))
        if snapshot is None:
            return None
        if snapshot.status is not VoteStatus.CLOSED or not snapshot.selections:
            return ()
        cards = {card.channel_id: card for card in snapshot.messages}
        destinations = await application.settings.publication_channels(
            (), "Vote", existing={channel_id: card.guild_id for channel_id, card in cards.items()}
        )
        posts: list[DesiredPost] = []
        for channel_id, (guild_id, locale) in destinations.items():
            with localization_scope(publication_localization(self.bot, guild_id, locale)):
                payload = render_poll_result(snapshot, cards[channel_id])
            posts.append(DesiredPost(channel_id=channel_id, guild_id=guild_id, surface="poll_result", payload=payload))
        return posts

    @override
    async def after_send(self, resource_key: str, message: discord.Message) -> None:
        """Leave the announcement as sent."""


def _add_reaction(message: discord.Message, emoji: str):
    async def add() -> None:
        await message.add_reaction(emoji)

    return add
