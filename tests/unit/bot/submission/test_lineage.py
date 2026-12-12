"""Private draft and attribution screens."""

from unittest.mock import AsyncMock, Mock

import pytest

from squid.bot.submission.form import VariationScreen
from squid.bot.submission.ui.impact import ImpactScreen
from squid.bot.submission.ui.lineage import LineageScreen
from squid.core.actors import UserActor
from squid.core.builds.application.queries import PublicBuildSummary
from squid.core.builds.domain import BuildStatus
from squid.core.builds.errors import BuildRevisionMismatchError
from squid.core.builds.models import Door
from squid.core.errors import AuthorizationError
from squid.core.submissions.application.build_drafts import BuildDraftEditor
from squid_ui.ext.discord.testing import stage
from tests.unit.records.application.test_edit_preview import preview, record


def door(identifier: int) -> Door:
    return Door(id=identifier, submission_status=BuildStatus.APPROVED, submitter_account_id=1)


async def test_creator_confirmation_requires_current_credit_and_revision() -> None:
    build = door(2)
    build.predecessor_id = 1
    build.credited_creator_account_ids = frozenset({9})
    uow = AsyncMock()
    uow.builds.get_for_update.return_value = build
    uow.builds.get.return_value = door(1)
    factory = Mock(return_value=AsyncMock())
    factory.return_value.__aenter__.return_value = uow
    editor = BuildDraftEditor(Mock(), Mock(), Mock(), Mock(), factory, actor=UserActor(account_id=9))
    submitter = BuildDraftEditor(Mock(), Mock(), Mock(), Mock(), factory, actor=UserActor(account_id=1))
    with pytest.raises(AuthorizationError):
        await submitter.confirm_lineage(2, build.revision)
    with pytest.raises(BuildRevisionMismatchError):
        await editor.confirm_lineage(2, build.revision + 1)
    uow.submission_drafts.confirm_lineage.assert_not_awaited()
    await editor.confirm_lineage(2, build.revision)
    uow.submission_drafts.confirm_lineage.assert_awaited_once_with(2, build.revision, 9)


async def test_lineage_keeps_the_source_and_confirmation_above_variations() -> None:
    build = door(2)
    build.predecessor_id = 1
    build.iteration_note = "Replaced the top row"
    related = tuple(PublicBuildSummary.from_build(door(key)) for key in (1, 3, 4, 5, 6, 7))
    screen = LineageScreen(build, related, confirmed=False, may_confirm=True)
    async with stage(screen) as ui:
        ui.control("confirm")
        assert any("Replaced the top row" in text for text in ui.texts())
        ui.assert_within_limits()
    async with stage(VariationScreen(build)) as ui:
        ui.control("describe")
        ui.assert_within_limits()


async def test_record_impact_compares_proposed_and_current_results() -> None:
    proposal = preview(record("Fastest door", "holds")).compared_with(preview(record("Fastest door", "loses")))
    screen = ImpactScreen(AsyncMock(return_value=proposal))
    await screen.comparison.reload()
    async with stage(screen) as ui:
        assert any("Fastest door" in text for text in ui.texts())
        ui.assert_within_limits()
