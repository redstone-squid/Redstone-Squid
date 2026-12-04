"""Moderators decide members' reports one build and kind at a time."""

from typing import Any
from unittest.mock import AsyncMock, create_autospec

from whenever import Instant

from squid.bot.catalogue.report_inbox import ReportInboxScreen
from squid.bot.utils.permissions import Grants
from squid.core.accounts.application.services import AccountService
from squid.core.accounts.domain import IdentityProvider
from squid.core.accounts.models import Account, AccountIdentity
from squid.core.actors import ActingContext, UserActor
from squid.core.builds.application import BuildQueryService
from squid.core.builds.domain import BuildCategory, BuildStatus
from squid.core.builds.models import Door
from squid.core.permissions.domain.catalogue import BUILD_SUBMISSION_RECLASSIFY, REPORT_RESOLVE
from squid.core.permissions.domain.models import PermissionNode
from squid.core.reports.application import CatalogueReports
from squid.core.reports.domain import ReportKind, ReportStatus
from squid.core.reports.models import CatalogueReport, ReportGroup
from squid_ui.ext.discord.testing import stage

CONTEXT = ActingContext.direct(UserActor(account_id=1))


def _report(kind: ReportKind, *, note: str | None = None, category: BuildCategory | None = None) -> CatalogueReport:
    report = CatalogueReport(build_id=12, kind=kind, note=note, category=category, reporter_id=3)
    report.created_at = Instant.from_utc(2026, 12, 1)
    return report


def _screen(
    *groups: ReportGroup, held: tuple[PermissionNode, ...] = (REPORT_RESOLVE, BUILD_SUBMISSION_RECLASSIFY)
) -> tuple[ReportInboxScreen, Any]:
    reports = create_autospec(CatalogueReports, instance=True)
    reports.open_groups.side_effect = lambda offset, limit, *, context: list(groups[offset : offset + limit])
    builds = create_autospec(BuildQueryService, instance=True)
    builds.get.return_value = Door(id=12, submission_status=BuildStatus.APPROVED, door_width=2, door_height=2)
    accounts = create_autospec(AccountService, instance=True)
    discord = AccountIdentity(provider=IdentityProvider.DISCORD, subject="555", display_name="squidder", id=1)
    accounts.get_accounts.return_value = {3: Account(id=3, identities=(discord,))}
    grants = Grants(frozenset(held), AsyncMock(return_value=True))
    return ReportInboxScreen(reports, builds, accounts, CONTEXT, grants), reports


def _keys(ui: object) -> set[str]:
    return set(ui.root.snapshot().handler_keys)  # type: ignore[attr-defined]


async def test_a_moderator_takes_down_a_build_reported_as_not_real() -> None:
    screen, reports = _screen(ReportGroup(12, ReportKind.INVALID, (_report(ReportKind.INVALID, note="Just a meme"),)))
    await screen._load()
    async with stage(screen, owner=object()) as ui:
        ui.assert_within_limits()
        text = "\n".join(ui.texts())
        assert "Not a real build, reported once" in text
        assert "Just a meme — <@555>" in text
        assert "fixed" not in _keys(ui)
        reports.open_groups.side_effect = lambda offset, limit, *, context: []
        form = await ui.press_for_form("take-down")
        await form.submit({"reason": "Memes go in #off-topic"})
        assert any("Taken down" in text for text in ui.texts())
        assert any("No reports are waiting" in text for text in ui.texts())
    reports.take_down.assert_awaited_once_with(12, "Memes go in #off-topic", context=CONTEXT)


async def test_a_wrong_category_offers_the_category_editor_and_pages_on() -> None:
    wrong = ReportGroup(
        12, ReportKind.WRONG_CATEGORY, (_report(ReportKind.WRONG_CATEGORY, category=BuildCategory.EXTENDER),)
    )
    data = ReportGroup(12, ReportKind.INCORRECT_DATA, (_report(ReportKind.INCORRECT_DATA, note="It is 3x3"),))
    screen, reports = _screen(wrong, data)
    await screen._load()
    async with stage(screen, owner=object()) as ui:
        ui.assert_within_limits()
        assert any("**Extender** — <@555>" in text for text in ui.texts())
        assert ui.query('Button[custom_id="ui:/builds/12/category"]').exists()
        assert {"fixed", "dismiss"} <= _keys(ui)
        await ui.press("next")
        assert any("Incorrect data, reported once" in text for text in ui.texts())
        await ui.press("fixed")
    reports.resolve.assert_awaited_once_with(12, ReportKind.INCORRECT_DATA, ReportStatus.ACTIONED, context=CONTEXT)


async def test_without_resolve_permission_reports_are_read_only() -> None:
    screen, _ = _screen(ReportGroup(12, ReportKind.INVALID, (_report(ReportKind.INVALID),)), held=())
    await screen._load()
    async with stage(screen, owner=object()) as ui:
        assert any("No details — <@555>" in text for text in ui.texts())
        assert not {"take-down", "dismiss", "fixed"} & _keys(ui)
