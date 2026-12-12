"""Members report a published build and add results for the releases it works in."""

from unittest.mock import AsyncMock, create_autospec

from squid.bot.catalogue.build_feedback import BuildReportScreen, BuildVersionsScreen
from squid.core.builds.application import BuildCompatibilityService, BuildQueryService
from squid.core.builds.domain import BuildCategory, BuildStatus
from squid.core.builds.domain.compatibility import PendingVersionResults, VersionCompatibility
from squid.core.builds.models import Door
from squid.core.reports.application import CatalogueReports
from squid.core.reports.domain import ReportKind
from squid.core.versions.domain import MinecraftVersion, ReleaseCatalogue
from squid_ui.ext.discord.testing import stage
from tests.support.services import bot_application


def _door() -> Door:
    build = Door(id=12, submission_status=BuildStatus.APPROVED, door_width=2, door_height=2)
    build.release_catalogue = ReleaseCatalogue(MinecraftVersion("Java", 1, 21, patch) for patch in range(5))
    build.effective_version_names = ["Java 1.21.0", "Java 1.21.1", "Java 1.21.2"]
    build.compatibility_evidence = (VersionCompatibility("Java 1.21.3", "incompatible"),)
    return build


async def test_report_sends_the_kind_and_its_details() -> None:
    reports = create_autospec(CatalogueReports, instance=True)
    screen = BuildReportScreen(_door(), AsyncMock(return_value=bot_application(catalogue_reports=reports)))
    async with stage(screen) as ui:
        ui.assert_within_limits()
        assert ui.has_text("use Versions instead")
        form = await ui.press("wrong-category", expect="form")
        await form.submit({"category": "Extender", "note": "It pushes blocks"})
        assert ui.has_text("Moderators will look at your report")
    reports.submit.assert_awaited_once_with(
        12, ReportKind.WRONG_CATEGORY, note="It pushes blocks", category=BuildCategory.EXTENDER
    )


async def test_versions_show_confirmed_and_waiting_results() -> None:
    pending = [PendingVersionResults(12, "Java 1.21.4", works=1, fails=2)]
    screen = BuildVersionsScreen(
        _door(),
        pending,
        may_decide=False,
        acting=AsyncMock(
            return_value=bot_application(
                build_compatibility=create_autospec(BuildCompatibilityService, instance=True),
                build_queries=create_autospec(BuildQueryService, instance=True),
            )
        ),
    )
    async with stage(screen) as ui:
        ui.assert_within_limits()
        assert ui.has_text("Works in: Java 1.21.0 \N{EN DASH} 1.21.2")
        assert ui.has_text("Does not work in: Java 1.21.3")
        assert ui.has_text("Waiting for confirmation")
        assert ui.has_text("Java 1.21.4: works (1), does not work (2)")
        assert not any("decide" in key for key in ui.root.snapshot().handler_keys)


async def test_maintainers_settle_a_release_and_members_add_results() -> None:
    build = _door()
    compatibility = create_autospec(BuildCompatibilityService, instance=True)
    compatibility.report.return_value = True
    compatibility.list_pending.return_value = []
    queries = create_autospec(BuildQueryService, instance=True)
    queries.get.return_value = build
    screen = BuildVersionsScreen(
        build,
        [PendingVersionResults(12, "Java 1.21.4", works=0, fails=2)],
        may_decide=True,
        acting=AsyncMock(return_value=bot_application(build_compatibility=compatibility, build_queries=queries)),
    )
    async with stage(screen) as ui:
        await ui.select("decide", ["Java 1.21.4"])
        ui.assert_within_limits()
        assert ui.has_text("What is true for Java 1.21.4?")
        await ui.press("fails")
        compatibility.settle_reports.assert_awaited_once_with(12, "Java 1.21.4", compatible=False)
        assert ui.has_text("Updated Java 1.21.4.")

        form = await ui.press("add", expect="form")
        await form.submit({"version": "1.21.4", "works": "works"})
    compatibility.report.assert_awaited_once_with(12, "1.21.4", compatible=True)


async def test_maintainer_can_review_a_release_on_a_later_page() -> None:
    pending = [PendingVersionResults(12, f"Java 1.21.{patch}", works=0, fails=1) for patch in range(30)]
    screen = BuildVersionsScreen(_door(), pending, may_decide=True, acting=AsyncMock())
    async with stage(screen) as ui:
        await ui.press(next(key for key in ui.root.snapshot().handler_keys if "__cursor_next." in key))
        options = ui.control("decide").payload["options"]
        assert [option["value"] for option in options] == [
            item.version for item in pending if ui.has_text(f"{item.version}:")
        ]
        await ui.select("decide", ["Java 1.21.29"])
        assert ui.has_text("What is true for Java 1.21.29?")
        assert ui.has_text("1 member says it does not work")
        ui.assert_within_limits()
