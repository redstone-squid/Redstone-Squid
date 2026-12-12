"""Private, read-only record previews for drafts and reviews."""

from collections.abc import Awaitable, Callable
from functools import partial
from typing import Any, override
from uuid import UUID

import squid_ui as sl
import squid_ui.ext.discord as sd
from squid.bot.catalogue.build_records import BuildRecords
from squid.bot.routes import AppRequest, AppRoutes, ScreenUnavailable
from squid.core.builds.domain import BuildStatus
from squid.core.i18n import tr
from squid.core.permissions.domain.catalogue import BUILD_SUBMISSION_APPROVE
from squid.core.records.application.preview import BuildProposal, RecordPreview
from squid_ui.ext.discord.target_types import ComponentsV2Target

router = AppRoutes()


class ImpactScreen(sd.Screen[None, Any, Any]):
    """Recompute while the associated draft or staged answers change."""

    policy = sd.ResponseSpec(audience="personal", timeout=600, live_updates=True, max_messages=2)

    def __init__(self, load: Callable[[], Awaitable[RecordPreview]]) -> None:
        self.load = load

    @sl.resource
    async def comparison(self) -> BuildRecords:
        return BuildRecords(await self.load())

    @override
    def render(self) -> tuple[sl.LayoutNode[ComponentsV2Target, AppRequest], ...]:
        heading = sl.heading(tr(t"record-impact-heading = If approved"))
        match self.comparison.status:
            case sl.resources.Ready(value=results):
                return heading, results
            case sl.resources.Failed():
                return heading, sl.note(tr(t"record-impact-failed = Could not compare records. Reopen to retry."))
            case _:
                return heading, sl.status(tr(t"record-impact-loading = Comparing records…"))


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
