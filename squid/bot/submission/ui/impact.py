"""Private, read-only record previews for build previews and reviews."""

from collections.abc import Awaitable, Callable
from dataclasses import KW_ONLY
from functools import partial
from typing import Any, override

import squid_ui as ui
from squid.bot.catalogue.build_records import BuildRecords
from squid.bot.routes import AppRequest, AppRoutes, ScreenUnavailable
from squid.bot.utils.permissions import member_can_view
from squid.core.builds.domain import BuildStatus
from squid.core.i18n import tr
from squid.core.permissions.domain.catalogue import BUILD_SUBMISSION_APPROVE
from squid.core.records.application.preview import BuildProposal, RecordPreview
from squid.core.voting.domain import BuildEditVoteTarget, BuildVoteTarget
from squid_ui.ext.discord import PressEvent, ResponseSpec, Screen
from squid_ui.ext.discord.target_types import ComponentsV2Target

router = AppRoutes()


class RecordImpact(ui.Component[ComponentsV2Target, AppRequest]):
    """Below a preview card, a few lines on the records a proposal would take.

    Record details opens the full comparison as a child of the preview. The summary
    recomputes whenever `load` reads state that changes, such as a draft's answers.
    Review cards and staff's review tools instead open it with `vote_action` and `review_action`.
    """

    load: Callable[[], Awaitable[RecordPreview]]
    open_tool: Callable[[PressEvent, ImpactScreen], Awaitable[None]]
    _: KW_ONLY
    authorize: Callable[[PressEvent], Awaitable[bool]] | None = None

    label = tr(t"record-impact-action = Check record impact")
    LINES = 5

    @ui.resource
    async def comparison(self) -> BuildRecords:
        return BuildRecords(await self.load())

    @override
    def render(self) -> tuple[ui.LayoutNode[ComponentsV2Target, AppRequest], ...]:
        heading = ui.heading(tr(t"record-impact-heading = If approved"), level=3)
        return heading, self.comparison.render(
            self._summary,
            loading=ui.status(tr(t"record-impact-loading = Comparing records…")),
            refreshing=ui.status(tr(t"record-impact-refreshing = Updating comparison…")),
            error=tr(t"record-impact-failed = Could not compare records."),
        )

    def _summary(self, records: BuildRecords) -> ui.LayoutNode[ComponentsV2Target, AppRequest]:
        summary = records.summary(self.LINES)
        if not records.records:
            return ui.stack(*summary)
        details = ui.action(tr(t"draft-preview-records = Record details"), self._details)
        return ui.stack(*summary, ui.action_row(details))

    async def _details(self, event: PressEvent) -> None:
        if self.authorize is not None and not await self.authorize(event):
            return
        await self.open_tool(event, ImpactScreen(self.load))

    @classmethod
    def review_action(cls, build_id: int) -> ui.semantic.Action:
        """Compare a pending build, for those who may approve it."""
        return ui.action(cls.label, review_impact.bind(build_id=build_id))

    @classmethod
    def vote_action(cls, vote_session_id: int) -> ui.semantic.Action:
        """Compare what an open review proposes, for anyone who can see its card."""
        return ui.action(cls.label, vote_impact.bind(vote_session_id=vote_session_id))


class ImpactScreen(Screen[None, Any, Any]):
    """Recompute while the associated draft or staged answers change."""

    load: Callable[[], Awaitable[RecordPreview]]

    policy = ResponseSpec(audience="personal", timeout=600, live_updates=True, max_messages=2)

    @ui.resource
    async def comparison(self) -> BuildRecords:
        return BuildRecords(await self.load())

    @override
    def render(self) -> tuple[ui.LayoutNode[ComponentsV2Target, AppRequest], ...]:
        heading = ui.heading(tr(t"record-impact-heading = If approved"))
        return heading, self.comparison.render(
            loading=ui.status(tr(t"record-impact-loading = Comparing records…")),
            refreshing=ui.status(tr(t"record-impact-refreshing = Updating comparison…")),
            error=tr(t"record-impact-failed = Could not compare records."),
        )


@router.route("/impact/{build_id}")
async def review_impact(request: AppRequest, build_id: int) -> ImpactScreen:
    """Compare a pending build for someone who may approve it."""
    actor = await request.client.actors.resolve(request, refresh=True)
    application = request.client.application_for(actor)
    await application.permissions.require(actor, BUILD_SUBMISSION_APPROVE)
    build = await application.builds.get(build_id)
    if build is None or build.submission_status is not BuildStatus.PENDING:
        raise ScreenUnavailable(tr(t"record-impact-unavailable = This build is no longer pending."))
    proposal = BuildProposal(build.id, build.revision, {})
    return ImpactScreen(partial(application.record_previews.proposal, proposal))


@router.route("/impact/votes/{vote_session_id}")
async def vote_impact(request: AppRequest, vote_session_id: int) -> ImpactScreen:
    """Compare what an open review proposes, for anyone who can see one of its cards in this server.

    The card already shows voters the proposal, so this needs no permission to view pending builds.
    """
    bot, guild = request.client, request.guild
    application = bot.current_application()
    session = await application.votes.get_session(vote_session_id)
    visible = False
    if session is not None and guild is not None:
        for card in session.messages:
            if card.guild_id == guild.id and await member_can_view(
                guild.get_channel_or_thread(card.channel_id), request.user.id
            ):
                visible = True
                break
    proposal = None
    if visible and session is not None and isinstance(session.target, BuildVoteTarget | BuildEditVoteTarget):
        build = await application.build_queries.get(session.target.build_id)
        proposal = None if build is None else BuildProposal.from_vote(session, build.revision)
    if proposal is None:
        raise ScreenUnavailable(tr(t"record-impact-vote-unavailable = This review is closed or unavailable."))
    return ImpactScreen(partial(application.record_previews.proposal, proposal))
