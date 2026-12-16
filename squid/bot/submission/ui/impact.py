"""Private, read-only record previews for drafts and reviews."""

from collections.abc import Awaitable, Callable
from functools import partial
from typing import Any, override
from uuid import UUID

import squid_ui as ui
import squid_ui.ext.discord as sd
from squid.bot.catalogue.build_records import BuildRecords
from squid.bot.routes import AppRequest, AppRoutes, ScreenUnavailable
from squid.core.builds.domain import BuildStatus
from squid.core.i18n import tr
from squid.core.permissions.domain.catalogue import BUILD_SUBMISSION_APPROVE
from squid.core.records.application.preview import BuildProposal, RecordPreview
from squid_ui.ext.discord import PressEvent, ResponseSpec, Screen
from squid_ui.ext.discord.target_types import ComponentsV2Target

router = AppRoutes()


class RecordImpact:
    """Open a fresh comparison for an editor, or link a review card to its saved subject."""

    label = tr(t"record-impact-action = Check record impact")

    def __init__(
        self,
        open_tool: Callable[[PressEvent, ImpactScreen], Awaitable[None]],
        load: Callable[[], Awaitable[RecordPreview]],
        *,
        authorize: Callable[[PressEvent], Awaitable[bool]] | None = None,
    ) -> None:
        self.open_tool = open_tool
        self.load = load
        self.authorize = authorize
        self.action = ui.action(self.label, sd.on_press(self.open), key="impact")

    async def open(self, event: PressEvent) -> None:
        if self.authorize is not None and not await self.authorize(event):
            return
        await self.open_tool(event, ImpactScreen(self.load))

    @classmethod
    def review_action(
        cls, build_id: int, *, submission: UUID | None = None, vote: int | None = None
    ) -> ui.semantic.RoutedAction:
        return ui.routed_action(
            cls.label,
            review_impact.custom_id(build_id=build_id, submission=submission, vote=vote),
            key="impact",
        )


class ImpactScreen(Screen[None, Any, Any]):
    """Recompute while the associated draft or staged answers change."""

    policy = ResponseSpec(audience="personal", timeout=600, live_updates=True, max_messages=2)

    def __init__(self, load: Callable[[], Awaitable[RecordPreview]]) -> None:
        self.load = load

    @ui.resource
    async def comparison(self) -> BuildRecords:
        return BuildRecords(await self.load())

    @override
    def render(self) -> tuple[ui.LayoutNode[ComponentsV2Target, AppRequest], ...]:
        heading = ui.heading(tr(t"record-impact-heading = If approved"))
        match self.comparison.status:
            case ui.resources.Ready(value=results):
                return heading, results
            case ui.resources.Failed():
                return heading, ui.note(tr(t"record-impact-failed = Could not compare records. Reopen to retry."))
            case _:
                return heading, ui.status(tr(t"record-impact-loading = Comparing records…"))


@router.route("/impact/{build_id}")
async def review_impact(
    request: AppRequest, build_id: int, submission: UUID | None = None, vote: int | None = None
) -> ImpactScreen:
    """Check current access before comparing a vote or pending approval."""
    actor = await request.client.actors.resolve(request, refresh=True)
    application = request.client.application_for(actor)
    if submission is not None:
        return ImpactScreen(partial(application.record_previews.submission, submission, vote))
    await application.permissions.require(actor, BUILD_SUBMISSION_APPROVE)
    build = await application.builds.get(build_id)
    if build is None or build.submission_status is not BuildStatus.PENDING:
        raise ScreenUnavailable(tr(t"record-impact-unavailable = This build is no longer pending."))
    proposal = BuildProposal(build.id, build.revision, {})
    return ImpactScreen(partial(application.record_previews.proposal, proposal))
