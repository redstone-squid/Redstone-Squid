"""Build browser actions participate in the UI's state transactions."""

from datetime import UTC, datetime
from typing import cast
from unittest.mock import AsyncMock, Mock

import discord
import pytest

import squid_ui as sl
import squid_ui.ext.discord as sd
from squid.bot.catalogue.browse import BuildBrowseScreen
from squid.bot.catalogue.build_feedback import BuildReportScreen
from squid.bot.catalogue.records import RecordsScreen
from squid.core.accounts.application import AccountService
from squid.core.actors import UserActor
from squid.core.builds.application import BuildQueryService
from squid.core.builds.application.queries import ListedBuild, PublicBuildSummary
from squid.core.builds.domain import BuildStatus, Credit
from squid.core.builds.models import Build, Door
from squid.core.catalogue.domain.titles import CatalogueName
from squid.core.pagination import Page
from squid.core.permissions.domain.catalogue import (
    BUILD_SUBMISSION_APPROVE,
    BUILD_SUBMISSION_CREATE,
    BUILD_SUBMISSION_REJECT,
    BUILD_SUBMISSION_VIEW_PENDING,
)
from squid.core.records.application import PublicRecordQueryService
from squid.core.records.application.read_models import PublicRecordSummary
from squid.core.records.application.standings import RecordStatus
from squid.core.records.domain import BuildKind, RecordCriterion
from squid.core.records.domain.models import RecordRelease
from squid.core.schematics.application import SchematicService
from squid.core.search.application import SearchService
from squid.core.search.application.fields import DEFAULT_FIELD_REGISTRY
from squid.core.search.application.results import BuildSearchHit, RecordSearchHit, SearchPage
from squid.core.search.domain import BuildQuery, RecordQuery, SearchMode, SearchScope
from squid_reactivity.topics import LocalTopicBus
from squid_ui.ext.discord.target_types import ComponentsV2Target
from squid_ui.ext.discord.testing import StagedUI, stage
from tests.support.catalogue import catalogue_name
from tests.support.discord import FakeClient
from tests.support.grants import grants
from tests.support.services import bot_application

pytestmark = pytest.mark.usefixtures("discord_screen_context")


def listed(build: Build) -> ListedBuild:
    """The catalogue list's entry for a build."""
    assert build.submission_status is not None
    submitter = build.submitter_account_id or 0
    return ListedBuild(
        PublicBuildSummary.from_build(build), build.submission_status, submitter, build.maintainer_account_ids
    )


def _summary(
    record_id: int,
    name: CatalogueName,
    *,
    criterion: RecordCriterion = RecordCriterion.SMALLEST,
    holders: tuple[int, ...] = (7,),
    release: RecordRelease | None = None,
) -> PublicRecordSummary:
    return PublicRecordSummary(
        record_id=record_id,
        catalogue_name=name,
        criterion=criterion,
        build_kind=BuildKind.DOOR,
        category_id=1,
        edition="Java",
        release=release,
        status=RecordStatus.RESOLVED,
        holder_build_ids=holders,
        holders=(),
        changed_at=datetime.now(UTC),
    )


def _screen(
    *,
    personal: bool = True,
    initial_id: int | None = 7,
    status: BuildStatus = BuildStatus.APPROVED,
    schematics_available: bool = False,
    schematic_attached: bool = True,
    video_enabled: bool = False,
    records: PublicRecordQueryService | None = None,
    initial_records: bool = False,
    record_tools: RecordsScreen | None = None,
    submitter_account_id: int | None = None,
    credits: list[Credit] | None = None,
    accounts: AccountService | None = None,
    search: SearchService | None = None,
) -> BuildBrowseScreen:
    build = Door(id=7, submission_status=status, submitter_account_id=submitter_account_id)
    build.credits = credits or []
    queries = AsyncMock(spec=BuildQueryService)
    queries.iterations.return_value = ((), ())
    queries.get.return_value = build
    queries.semantic.return_value = build
    queries.list_page.return_value = Page(items=(build,), total=1, next=None, prev=None)
    queries.list_entries.return_value = Page(items=(listed(build),), total=1, next=None, prev=None)
    default_search = AsyncMock(spec=SearchService)
    default_search.fields.return_value = DEFAULT_FIELD_REGISTRY
    default_search.search.return_value = SearchPage(hits=(), total=0, next=None, prev=None)
    schematics = Mock(
        spec=SchematicService, available=schematics_available, videos=Mock(enabled=True) if video_enabled else None
    )

    schematics.featured_for_build.return_value = Mock() if schematic_attached else None

    def render_build(build: Build) -> sl.LayoutNode[ComponentsV2Target, sd.Request]:
        return sl.paragraph(f"Build #{build.id}")

    async def refresh_posts(_build_id: int) -> None:
        pass

    client = FakeClient.serving(
        bot_application(
            build_queries=queries,
            search=search or default_search,
            schematics=schematics,
            public_records=records or AsyncMock(spec=PublicRecordQueryService),
            accounts=accounts or AsyncMock(spec=AccountService),
        )
    )
    return BuildBrowseScreen(
        client,
        AsyncMock(return_value=UserActor(account_id=1, discord_user_id=1)),
        personal=personal,
        topics=LocalTopicBus(),
        initial_build=build if initial_id is not None else None,
        render_build=render_build,
        grants=grants(
            BUILD_SUBMISSION_CREATE, BUILD_SUBMISSION_VIEW_PENDING, BUILD_SUBMISSION_APPROVE, BUILD_SUBMISSION_REJECT
        ),
        actor_account_id=1,
        refresh_posts=refresh_posts,
        record_tools=record_tools,
        initial_records=initial_records,
    )


async def submit_search(ui: StagedUI[BuildBrowseScreen], query: str, sort: str = "") -> None:
    if ui.component._guided is not None:
        await ui.press("guided-search")
    ui.component._sort = sort
    await ui.press("guided-search")
    assert ui.component._guided is not None
    form = await ui.press("advanced", expect="form")
    await form.submit({"query": query})
    assert ui.component._guided.query.text == query


async def test_public_detail_rechecks_visibility_before_rendering() -> None:
    async with stage(_screen(status=BuildStatus.PENDING, personal=False)) as ui:
        assert "Build #7" not in ui.texts()
        assert "-# That build is no longer available." in ui.texts()


@pytest.mark.parametrize("records", [False, True], ids=["build", "record"])
async def test_search_opens_full_build_and_preserves_results(records: bool) -> None:
    screen = _screen(initial_id=None, schematics_available=True)
    hit = (
        RecordSearchHit("record:10", catalogue_name("Fastest door", "Java"), 7, "Door", RecordCriterion.FASTEST)
        if records
        else BuildSearchHit("7", catalogue_name("Door"), "approved", "A door")
    )
    service = cast(AsyncMock, screen._client.current_application().search)
    service.search.return_value = SearchPage(hits=(hit,), total=1, next=None, prev=None)
    async with stage(screen) as ui:
        await submit_search(ui, "door", "")
        results = screen._results
        # Choosing a result opens the full build in one step.
        await ui.select("search.open", [f"{hit.resource_kind}:{hit.source_id}"])

        assert "Build #7" in ui.texts()
        assert ui.is_visible("schematic-tools")
        await ui.press("more-actions")
        report = ui.query('Button[label="Report"]').all()[0].node
        assert isinstance(report, discord.ui.Button)
        assert report.custom_id is not None
        match = BuildReportScreen.open.router.resolve(report.custom_id.removeprefix("ui:"))
        assert match.endpoint is BuildReportScreen.open
        opened = await BuildReportScreen.open.function(
            BuildReportScreen, Mock(spec=sd.Request, client=screen._client), **match.arguments
        )
        async with stage(opened) as feedback:
            await feedback.press("incorrect-data", expect="form")
        assert ui.is_visible(selector='Button[custom_id="ui:/builds/7/versions"]')
        assert not ui.is_visible("open-build")
        ui.assert_within_limits()

        await ui.press("search.back")
        assert screen._results is results
        assert ui.is_visible("search.open")
        assert service.search.await_count == 1


@pytest.mark.parametrize(("submitter_account_id", "editable"), [(1, True), (2, False)])
async def test_only_the_submitter_or_an_editor_gets_edit(submitter_account_id: int, editable: bool) -> None:
    async with stage(_screen(submitter_account_id=submitter_account_id)) as ui:
        await ui.press("more-actions")
        assert ui.is_visible(selector='Button[custom_id="ui:/builds/7/edit"]') is editable


async def test_records_open_holders_and_preserve_the_selected_record() -> None:
    records = AsyncMock(spec=PublicRecordQueryService)
    records.list_page.return_value = Page(
        items=(_summary(1, catalogue_name("Smallest 2x2 door"), holders=(7, 9)),),
        total=1,
        next=None,
        prev=None,
    )
    async with stage(_screen(initial_id=None, records=records, initial_records=True)) as ui:
        ui.assert_within_limits()
        assert "## Records" in ui.texts()
        await ui.press("all-criteria")
        await ui.select("records.open", ["1"])
        await ui.press("holder-7")
        assert "Build #7" in ui.texts()
        await ui.press("linked-build.back")
        assert "## Smallest 2x2 door" in ui.texts()
        assert ui.has_text("Lowest volume")
        assert ui.has_text("Builds sharing this record")
        assert not any("unresolved" in text or "no_candidate" in text for text in ui.texts())
        assert ui.is_visible("holder-9")
        await ui.press("all-builds")
        assert "## Build catalogue" in ui.texts()
        ui.assert_within_limits()


@pytest.mark.parametrize("records", [False, True])
async def test_query_expression_is_submitted_from_the_guided_search(records: bool) -> None:
    screen = _screen(initial_id=None)
    if records:
        screen._mode = "records"
    async with stage(screen) as ui:
        typed = "  door   KIND:door  "
        await submit_search(ui, typed, "-created_at")
        request = cast(AsyncMock, screen._client.current_application().search).search.call_args.args[0]
        assert request.mode is SearchMode.LEXICAL
        assert request.scope is (SearchScope.RECORDS if records else SearchScope.BUILDS)
        assert isinstance(request.parsed_query, RecordQuery if records else BuildQuery)
        if records:
            assert request.parsed_query.normalized.endswith("AND version_scope:all_time")
        else:
            assert request.parsed_query is screen._query.parsed
        assert request.query == typed
        assert screen._query.parsed.normalized == "door AND kind:door"
        await ui.press("guided-search")
        assert ui.has_text(typed)
        await ui.press("guided-search")
        form = await ui.press("advanced", expect="form")
        query_input = next(item for item in form.modal.walk_children() if isinstance(item, discord.ui.TextInput))
        assert query_input.default == typed
        assert ("## Records" if records else "## Search results") in ui.texts()
        assert not ui.has_text("Search by meaning")
        ui.assert_within_limits()
