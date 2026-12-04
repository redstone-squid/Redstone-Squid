"""Members report a published build and add results for the releases it works in."""

from unittest.mock import AsyncMock, create_autospec

from squid.bot.catalogue.build_feedback import BuildReportScreen, BuildVersionsScreen
from squid.core.actors import ActingContext, UserActor
from squid.core.builds.application import BuildQueryService, BuildService
from squid.core.builds.domain import BuildCategory, BuildStatus
from squid.core.builds.domain.compatibility import PendingVersionResults, VersionCompatibility
from squid.core.builds.models import Door
from squid.core.reports.application import CatalogueReports
from squid.core.reports.domain import ReportKind
from squid.core.versions.domain import MinecraftVersion, ReleaseCatalogue
from squid_ui.ext.discord.testing import stage

CONTEXT = ActingContext.direct(UserActor(account_id=7))


def _door() -> Door:
    build = Door(id=12, submission_status=BuildStatus.APPROVED, door_width=2, door_height=2)
    build.release_catalogue = ReleaseCatalogue(MinecraftVersion("Java", 1, 21, patch) for patch in range(5))
    build.effective_version_names = ["Java 1.21.0", "Java 1.21.1", "Java 1.21.2"]
    build.compatibility_evidence = (VersionCompatibility("Java 1.21.3", "incompatible"),)
    return build


def _key(ui: object, suffix: str) -> str:
    return next(key for key in ui.root.snapshot().handler_keys if key.endswith(suffix))  # type: ignore[attr-defined]


async def test_report_sends_the_kind_and_its_details() -> None:
    reports = create_autospec(CatalogueReports, instance=True)
    screen = BuildReportScreen(_door(), reports, AsyncMock(return_value=CONTEXT))
    async with stage(screen, owner=object()) as ui:
        ui.assert_within_limits()
        assert any("use Versions instead" in text for text in ui.texts())
        form = await ui.press_for_form(_key(ui, "wrong-category"))
        await form.submit({"category": "Extender", "note": "It pushes blocks"})
        assert any("Moderators will look at your report" in text for text in ui.texts())
    reports.submit.assert_awaited_once_with(
        12, ReportKind.WRONG_CATEGORY, note="It pushes blocks", category=BuildCategory.EXTENDER, context=CONTEXT
    )


async def test_versions_show_confirmed_and_waiting_results() -> None:
    pending = [PendingVersionResults(12, "Java 1.21.4", works=1, fails=2)]
    screen = BuildVersionsScreen(
        _door(),
        pending,
        may_decide=False,
        builds=create_autospec(BuildService, instance=True),
        queries=create_autospec(BuildQueryService, instance=True),
        acting=AsyncMock(return_value=CONTEXT),
    )
    async with stage(screen, owner=object()) as ui:
        ui.assert_within_limits()
        text = "\n".join(ui.texts())
        assert "Works in: Java 1.21.0 \N{EN DASH} 1.21.2" in text
        assert "Does not work in: Java 1.21.3" in text
        assert "Java 1.21.4: 1 say it works, 2 say it does not" in text
        assert not any(key.endswith("decide") for key in ui.root.snapshot().handler_keys)


async def test_maintainers_settle_a_release_and_members_add_results() -> None:
    build = _door()
    builds = create_autospec(BuildService, instance=True)
    builds.report_compatibility.return_value = True
    builds.pending_version_results.return_value = []
    queries = create_autospec(BuildQueryService, instance=True)
    queries.get.return_value = build
    screen = BuildVersionsScreen(
        build,
        [PendingVersionResults(12, "Java 1.21.4", works=0, fails=2)],
        may_decide=True,
        builds=builds,
        queries=queries,
        acting=AsyncMock(return_value=CONTEXT),
    )
    async with stage(screen, owner=object()) as ui:
        await ui.select(_key(ui, "decide"), ["Java 1.21.4"])
        ui.assert_within_limits()
        assert any("What is true for Java 1.21.4?" in text for text in ui.texts())
        await ui.press(_key(ui, "fails"))
        builds.settle_version_results.assert_awaited_once_with(12, "Java 1.21.4", compatible=False, context=CONTEXT)
        assert any("Updated Java 1.21.4." in text for text in ui.texts())

        form = await ui.press_for_form(_key(ui, "add"))
        await form.submit({"version": "1.21.4", "works": "works"})
    builds.report_compatibility.assert_awaited_once_with(12, "1.21.4", compatible=True, context=CONTEXT)
