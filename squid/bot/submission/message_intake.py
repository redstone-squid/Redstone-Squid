"""Index opted-in build-log messages and prepare recalculation proposals."""

import logging
from typing import TYPE_CHECKING, Any
from uuid import uuid7

import discord

import squid_ui as ui
from squid.bot.routes import AppRequest
from squid.bot.submission.indexing import BuildIndexingStickyMessage
from squid.bot.submission.ingestion import ingest_message_bundle, message_bundle_run_id
from squid.bot.submission.message_context import assemble_bundle
from squid.bot.submission.ui import controls as build_controls
from squid.bot.submission.ui.inference import InferenceCandidatesScreen
from squid.bot.ui import error_node, text_node
from squid.bot.utils.permissions import allows, enforce
from squid.bot.utils.sticky_message import StickyMessage
from squid.core.accounts.domain import IdentityProvider
from squid.core.errors import AuthorizationError, NotFoundError
from squid.core.i18n import tr
from squid.core.permissions.domain.catalogue import BUILD_SUBMISSION_RECALC
from squid.core.submissions.domain.identity import discord_uuid7
from squid.core.submissions.errors import DraftCapacityExceededError
from squid_i18n import md_tr
from squid_ui.ext.discord.contracts import FacadeContent

if TYPE_CHECKING:
    import squid.bot.app

logger = logging.getLogger(__name__)

# Control sticky reminders independently of account indexing preferences.
# The bool annotation keeps type checkers from treating the guarded branches as unreachable.
CONSENT_STICKY_ENABLED: bool = False


class BuildMessageIntake[BotT: squid.bot.app.RedstoneSquid]:
    """Handle build-log ingestion and message recalculation."""

    def __init__(self, bot: BotT) -> None:
        self.bot = bot
        self.indexing_sticky: StickyMessage = BuildIndexingStickyMessage(bot.background_tasks)

    async def close(self) -> None:
        """Stop pending indexing reminder updates when the cog unloads."""
        await self.indexing_sticky.close()

    async def _is_build_log_message(self, message: discord.Message) -> bool:
        """Check the shared author/channel eligibility rule for ingestion and recalculation."""
        if message.author.bot or not isinstance(message.channel, discord.TextChannel):
            return False
        settings = await self.bot.recent_runtime_settings()
        return message.channel.id in settings.build_log_channel_ids

    async def infer_build_from_message(self, message: discord.Message) -> None:
        """Ingest an eligible build log message when its author has enabled indexing."""
        if not await self._is_build_log_message(message):
            return
        assert isinstance(message.channel, discord.TextChannel)
        account = await self.bot.current_application().accounts.get_account_by_identity(
            IdentityProvider.DISCORD, str(message.author.id)
        )
        # ORM identity columns may still be None before flush.
        if (
            account is None
            or account.id is None  # pyright: ignore[reportUnnecessaryComparison]
            or not account.discord_build_indexing_enabled
        ):
            logger.debug(
                "Skipping build inference for indexing-disabled author %s in channel %s",
                message.author.id,
                message.channel.id,
            )
            if CONSENT_STICKY_ENABLED:
                await self.indexing_sticky.trigger(message.channel)
            return

        if CONSENT_STICKY_ENABLED:
            self.indexing_sticky.record_activity(message.channel.id)
        preceding = [item async for item in message.channel.history(before=message, limit=3)]
        preceding.reverse()
        try:
            run_id = await ingest_message_bundle(
                [message],
                preceding,
                self.bot.application_for,
                model=self.bot.inference_model,
                reasoning_effort=self.bot.inference_reasoning_effort,
            )
        except DraftCapacityExceededError:
            logger.warning(
                "Automated submission intake is full; skipped message %s in channel %s", message.id, message.channel.id
            )
            return
        await self.bot.refresh_posts("inference_run", str(run_id))

    async def can_recalculate(self, request: AppRequest, message: discord.Message) -> bool:
        """Whether `recalculate` has something to do on this message for the caller."""
        if request.user.id == message.author.id and await self._unread(request, message) is not None:
            return True
        return await self._is_build_log_message(message) and await allows(request, BUILD_SUBMISSION_RECALC)

    async def recalculate(self, request: AppRequest, message: discord.Message) -> FacadeContent[Any]:
        """Review proposed build corrections inferred from this message.

        Authors whose own message could not be read get to retry that instead, which needs no permission.
        """
        if request.user.id == message.author.id and (retry := await self._unread(request, message)) is not None:
            return retry
        await enforce(request, BUILD_SUBMISSION_RECALC)
        if not await self._is_build_log_message(message):
            return error_node(
                tr(t"bot-submission-submit-nothing-to-recalculate = Nothing to recalculate"),
                tr(
                    t"submit-build-log-channel-required = Builds are only read "
                    t"out of messages posted in a build log channel."
                ),
            )

        accounts = self.bot.current_application().accounts
        if request.user.id == message.author.id:
            account = await accounts.get_or_create_identity(IdentityProvider.DISCORD, str(request.user.id))
            return await self.propose_recalculation(request, message, owner_account_id=account.id)

        account = await accounts.get_account_by_identity(IdentityProvider.DISCORD, str(message.author.id))
        if (
            account is None
            or account.id is None  # pyright: ignore[reportUnnecessaryComparison]
            or not account.discord_build_indexing_enabled
        ):
            user_id = message.author.id
            if CONSENT_STICKY_ENABLED and isinstance(message.channel, discord.TextChannel):
                await self.indexing_sticky.trigger(message.channel)
            return error_node(
                tr(t"submit-author-indexing-off = Automatic indexing is off"),
                md_tr(
                    t"submit-author-indexing-required = The author of this "
                    t"message ({(user_mention := ui.mention(user_id))}) has automatic indexing turned off. They can enable it before "  # noqa: F841 - captured text identifier
                    t"this build can be ingested.",
                ),
            )

        return await self.propose_recalculation(request, message, owner_account_id=account.id)

    async def _unread(self, request: AppRequest, message: discord.Message) -> InferenceCandidatesScreen | None:
        """Reopen the message's intake if it was retained but never finished."""
        run_id = message_bundle_run_id([message])
        application = request.client.application_for(await request.client.actors.resolve(request))
        try:
            retained = await application.submission_inference.get(run_id)
        except NotFoundError, AuthorizationError:
            return None
        return None if retained.completed else InferenceCandidatesScreen(run_id, (), completed=False)

    async def propose_recalculation(
        self,
        request: AppRequest,
        message: discord.Message,
        *,
        owner_account_id: int,
    ) -> FacadeContent[Any]:
        """Retain inferred candidates and return review controls without submitting builds."""
        application = request.client.application_for(await request.client.actors.resolve(request))
        run_id = (
            discord_uuid7(request.interaction.id, f"discord-recalculation:{request.interaction.id}")
            if request.interaction is not None
            else uuid7()
        )
        bundle = await assemble_bundle([message], preceding=(), include_images=True)
        candidates = await application.submission_inference.infer(
            run_id,
            owner_account_id,
            bundle,
            purpose="recalculation",
            model=self.bot.inference_model,
            reasoning_effort=self.bot.inference_reasoning_effort,
        )
        proposals = [
            await application.submission_recalculations.create(
                run_id=run_id,
                index=index,
                owner_account_id=owner_account_id,
                source_message_id=message.id,
                candidate=candidate.spec,
            )
            for index, candidate in enumerate(candidates)
        ]
        if not proposals:
            return text_node(
                tr(t"build-recalculation-empty = No build candidates were inferred. Existing builds were preserved.")
            )
        return tuple(
            ui.cluster(
                ui.paragraph(
                    tr(
                        t"build-recalculation-candidate = Recalculation candidate {number}: review and choose its target build."
                    )
                ),
                ui.action_row(
                    ui.action(
                        tr(t"build-recalculation-review = Review changes"),
                        build_controls.reopen_revision.bind(proposal_id=proposal.id),
                        key=f"review-{proposal.id}",
                    )
                ),
            ).unbreakable()
            for number, proposal in enumerate(proposals, start=1)
        )
