"""Create vote sessions from Discord and request their initial card refresh.

The post reconciler and vote renderer own subsequent publication and updates.
"""

import logging
from typing import TYPE_CHECKING

import discord

from squid.core.actors import ActingContext
from squid.core.builds.domain import BuildStatus
from squid.core.builds.models import Build
from squid.core.voting.domain import VoteKind, VoteMenu

if TYPE_CHECKING:
    import squid.bot.app

logger = logging.getLogger(__name__)


async def ensure_build_review(
    bot: squid.bot.app.RedstoneSquid,
    build: Build,
) -> int | None:
    """Create or resume a pending build's review session and request card publication.

    A persisted build and submitter account are required. Session creation is
    serialized by build; repeating the call reuses its initial review session.
    Configured destination guilds determine the shared option presets.

    Returns:
        The session ID, or None when no guild has a vote channel configured.
    """
    # ORM identity columns may still be None before flush.
    if build.id is None or build.submitter_account_id is None:  # pyright: ignore[reportUnnecessaryComparison]
        msg = "A persisted build and submitter account are required for review."
        raise ValueError(msg)
    if build.submission_status != BuildStatus.PENDING:
        msg = "The build must be pending to post it."
        raise ValueError(msg)
    application = bot.current_application()
    channels = await application.settings.publication_channels((guild.id for guild in bot.guilds), "Vote")
    if not channels:
        # Options come from destination guilds, so no channels means no session.
        # The build is already committed: raising for this setup gap would report a
        # successful submission as failed and keep its event delivery retrying.
        logger.warning(
            "No configured Discord vote channel is available for build review; build %s has no vote card.",
            build.id,
            extra={"squid.build.id": build.id},
        )
        return None

    presets = await application.votes.emoji_presets(
        tuple(sorted({guild_id for guild_id, _ in channels.values()})), VoteKind.BUILD
    )
    menu = VoteMenu.shared([preset.menu for preset in presets.values()])

    settings = await application.settings.get_runtime()
    session_id = await application.votes.ensure_build_submission_vote(
        author_account_id=build.submitter_account_id,
        pass_threshold=settings.build_vote_pass_threshold,
        fail_threshold=settings.build_vote_fail_threshold,
        build_id=build.id,
        changes=[("submission_status", BuildStatus.PENDING, BuildStatus.APPROVED)],
        menu=menu,
    )
    await bot.refresh_posts("vote_session", str(session_id))
    return session_id


async def start_delete_log_vote(
    bot: squid.bot.app.RedstoneSquid,
    *,
    context: ActingContext,
    target_message: discord.Message,
) -> int:
    """Open a deletion vote whose card belongs in the target channel."""
    if target_message.guild is None:
        msg = "Delete-log votes require a guild message."
        raise ValueError(msg)

    application = bot.open(context)
    preset = await application.votes.emoji_preset(target_message.guild.id, VoteKind.DELETE_LOG)
    settings = await application.settings.get_runtime()
    session_id = await application.votes.start_delete_log_vote(
        pass_threshold=settings.delete_vote_pass_threshold,
        fail_threshold=settings.delete_vote_fail_threshold,
        message_id=target_message.id,
        channel_id=target_message.channel.id,
        server_id=target_message.guild.id,
        menu=preset.menu,
    )
    await bot.refresh_posts("vote_session", str(session_id))
    return session_id
