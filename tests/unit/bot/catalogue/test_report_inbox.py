"""Moderators decide members' reports one build or record and kind at a time."""

from types import SimpleNamespace
from typing import Any, override
from unittest.mock import AsyncMock, create_autospec

from whenever import Instant

import squid_ui as ui
import squid_ui_widgets as widgets
from squid.bot.app import RedstoneSquid
from squid.bot.catalogue.report_inbox import ReportInbox
from squid.bot.frame import ScreenFrame
from squid.bot.routes import AppRequest
from squid.bot.utils.permissions import Grants
from squid.core.accounts.domain import IdentityProvider
from squid.core.accounts.models import Account, AccountIdentity
from squid.core.actors import ActingContext, UserActor
from squid.core.builds.domain import BuildStatus
from squid.core.builds.domain.models import BuildKind
from squid.core.builds.models import Door
from squid.core.catalogue.domain.titles import FormalHeading
from squid.core.permissions.domain.catalogue import BUILD_SUBMISSION_RECLASSIFY, REPORT_RESOLVE
from squid.core.permissions.domain.models import PermissionNode
from squid.core.reports.application import CatalogueReports, ReportCase
from squid.core.reports.domain import ReportKind, ReportStatus
from squid.core.reports.models import CatalogueReport, ReportGroup
from squid_ui.ext.discord import Screen
from squid_ui.ext.discord.testing import stage
from tests.support.catalogue import catalogue_name
from tests.support.discord import FakeClient
from tests.support.services import bot_application


class InboxScreen(Screen[None, Any, RedstoneSquid]):
    """The screen around the inbox, which places its Back."""

    inbox: ReportInbox

    @override
    def setup(self) -> None:
        self.navigation = widgets.Navigation()

    @override
    def render(self) -> ScreenFrame[AppRequest]:
        ui.provide(widgets.navigation.current, self.navigation)
        return ScreenFrame(body=self.inbox)


CONTEXT = ActingContext.direct(UserActor(account_id=1))


def _report(kind: ReportKind, *, note: str | None = None, category: BuildKind | None = None) -> CatalogueReport:
    if kind is ReportKind.BETTER_BUILD:
        report = CatalogueReport(record_id=40, kind=kind, note=note, reporter_id=3)
    else:
        report = CatalogueReport(build_id=12, kind=kind, note=note, category=category, reporter_id=3)
    report.created_at = Instant.from_utc(2026, 12, 1)
    return report


def _group(kind: ReportKind, *reports: CatalogueReport) -> ReportGroup:
    if kind is ReportKind.BETTER_BUILD:
        return ReportGroup(None, 40, kind, reports)
    return ReportGroup(12, None, kind, reports)


def _screen(
    *groups: ReportGroup,
    held: tuple[PermissionNode, ...] = (REPORT_RESOLVE, BUILD_SUBMISSION_RECLASSIFY),
    record: object = None,
) -> tuple[InboxScreen, Any]:
    build = Door(id=12, submission_status=BuildStatus.APPROVED, door_width=2, door_height=2)
    discord = AccountIdentity(provider=IdentityProvider.DISCORD, subject="555", display_name="squidder", id=1)
    reporters = {3: Account(id=3, identities=(discord,))}
    cases = [
        ReportCase(group, None, record, reporters)  # type: ignore[arg-type]
        if group.record_id is not None
        else ReportCase(group, build, None, reporters)
        for group in groups
    ]
    reports = create_autospec(CatalogueReports, instance=True)
    reports.inbox_case.side_effect = lambda offset: (
        (cases[offset], offset + 1 < len(cases)) if offset < len(cases) else (None, False)
    )
    grants = Grants(frozenset(held), AsyncMock(return_value=True))
    client = FakeClient.serving(bot_application(catalogue_reports=reports))
    return InboxScreen(ReportInbox(client, CONTEXT, grants, "https://squid.example")), reports


async def test_a_moderator_takes_down_a_build_reported_as_not_real() -> None:
    screen, reports = _screen(_group(ReportKind.INVALID, _report(ReportKind.INVALID, note="Just a meme")))
    async with stage(screen) as staged:
        staged.assert_within_limits()
        assert staged.has_text("Not a real build, reported once")
        assert staged.has_text("Just a meme — <@555>")
        assert not staged.is_visible("Mark fixed")
        reports.inbox_case.side_effect = lambda offset: (None, False)
        form = await staged.press("Take down", expect="form")
        await form.submit({"reason": "Memes go in #off-topic"})
        assert staged.has_text("No reports are waiting")
    reports.take_down.assert_awaited_once_with(12, message="Memes go in #off-topic")


async def test_a_wrong_category_offers_the_category_editor_and_pages_on() -> None:
    wrong = _group(ReportKind.WRONG_CATEGORY, _report(ReportKind.WRONG_CATEGORY, category=BuildKind.EXTENDER))
    data = _group(ReportKind.INCORRECT_DATA, _report(ReportKind.INCORRECT_DATA, note="It is 3x3"))
    screen, reports = _screen(wrong, data)
    async with stage(screen) as staged:
        staged.assert_within_limits()
        assert staged.has_text("**Piston extender** — <@555>")
        assert staged.is_visible(selector='Button[custom_id="ui:/builds/12/category"]')
        assert all(staged.is_visible(name) for name in ("Mark fixed", "Dismiss"))
        await staged.press("Next")
        assert staged.has_text("Incorrect data, reported once")
        await staged.press("Mark fixed")
    reports.resolve_build.assert_awaited_once_with(12, ReportKind.INCORRECT_DATA, ReportStatus.ACTIONED)


async def test_read_full_reports_and_return_to_the_same_case() -> None:
    kind = ReportKind.INCORRECT_DATA
    long_note = "x" * 1980 + " final detail"
    data = _group(kind, *(_report(kind, note=long_note) for _ in range(8)), _report(kind, note="Ninth report"))
    screen, reports = _screen(_group(ReportKind.INVALID, _report(ReportKind.INVALID)), data)
    async with stage(screen) as staged:
        assert not staged.is_visible("Read full reports")
        await staged.press("Next")
        assert not staged.has_text("Ninth report")
        await staged.press("Read full reports")
        assert staged.has_text(long_note)
        assert not any(staged.is_visible(name) for name in ("Mark fixed", "Dismiss", "Take down"))
        for _ in range(8):
            if staged.has_text("Ninth report"):
                break
            await staged.press(selector='Button[label="Next"]')
        assert staged.has_text("Ninth report")
        await staged.press("Back")
        assert staged.is_visible("Mark fixed")
        assert staged.has_text("Incorrect data, reported 9 times")
        await staged.press("Previous")
        assert staged.is_visible("Take down")
    assert reports.inbox_case.await_count == 3


async def test_without_resolve_permission_reports_are_read_only() -> None:
    screen, _ = _screen(_group(ReportKind.INVALID, _report(ReportKind.INVALID)), held=())
    async with stage(screen) as staged:
        assert staged.has_text("No details — <@555>")
        assert not any(staged.is_visible(name) for name in ("Take down", "Dismiss", "Mark fixed"))


async def test_a_record_report_lists_every_holder_and_links_the_record() -> None:
    holders = [SimpleNamespace(catalogue_name=catalogue_name(name)) for name in ("Fast 2x2 Door", "Slim 2x2 Door")]
    record = SimpleNamespace(
        record_id=40,
        edition="Java",
        catalogue_name=SimpleNamespace(formal=FormalHeading("Fastest 2x2 Door", "Piston")),
        holder_builds=holders,
    )
    note = "A 0.3s door on my server, not submitted yet"
    screen, reports = _screen(
        _group(ReportKind.BETTER_BUILD, _report(ReportKind.BETTER_BUILD, note=note)), record=record
    )
    async with stage(screen) as staged:
        staged.assert_within_limits()
        assert staged.has_text("Another build should hold this, reported once")
        assert staged.has_text("Held by Fast 2x2 Door\nHeld by Slim 2x2 Door")
        assert staged.has_text(f"{note} — <@555>")
        assert staged.is_visible(selector='Button[url="https://squid.example/records/java/40"]')
        assert not staged.is_visible("Take down")
        await staged.press("Mark fixed")
    reports.resolve_record.assert_awaited_once_with(40, ReportStatus.ACTIONED)
