"""Build browser actions participate in the UI's state transactions."""

from datetime import UTC, datetime
from types import SimpleNamespace
from typing import cast
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import anyio
import discord
import pytest

import squid_ui as sl
import squid_ui.ext.discord as sd
from squid.bot.actors import discord_interaction_scope, invocation_context
from squid.bot.catalogue.browse import BuildBrowseScreen, _BuildDetail, _open_credit
from squid.bot.catalogue.build_feedback import BuildReportScreen
from squid.bot.catalogue.records import RecordsScreen
from squid.bot.routes import ScreenUnavailable
from squid.bot.ui import HOST_DEFAULTS
from squid.core.accounts.application import AccountService
from squid.core.actors import ActingContext, AnonymousActor, UserActor, current_acting_context
from squid.core.builds.application import BuildListSort, BuildQueryService
from squid.core.builds.application.queries import ListedBuild, PublicBuildSummary
from squid.core.builds.domain import BuildStatus, Credit, CreditRole
from squid.core.builds.models import Build, Door
from squid.core.catalogue.domain.titles import CatalogueName
from squid.core.pagination import Page, PageAnchor, PageCursor, PageSelector
from squid.core.permissions.domain.catalogue import (
    BUILD_SUBMISSION_APPROVE,
    BUILD_SUBMISSION_CREATE,
    BUILD_SUBMISSION_REJECT,
    BUILD_SUBMISSION_VIEW_PENDING,
    RECORD_ENTRY_INSPECT,
)
from squid.core.records.application import PublicRecordQueryService, RecordService
from squid.core.records.application.read_models import PublicRecordSummary, RecordListFilters
from squid.core.records.application.standings import RecordStatus
from squid.core.records.domain import BuildKind, RecordCriterion, RecordVersionShortcut
from squid.core.records.domain.models import RecordRelease
from squid.core.schematics.application import SchematicService
from squid.core.search.application import SearchService
from squid.core.search.application.fields import DEFAULT_FIELD_REGISTRY
from squid.core.search.application.results import BuildSearchHit, RecordSearchHit, SearchPage
from squid.core.search.domain import BuildQuery, RecordQuery, SearchMode, SearchRequest, SearchResultAnchor, SearchScope
from squid.core.suggestions.application import Candidate, SuggestionRegistry, SuggestionService
from squid.core.suggestions.application import SuggestionSource as RegisteredSource
from squid_i18n import Text
from squid_reactivity.topics import LocalTopicBus
from squid_ui.ext.discord.target_types import ComponentsV2Target
from squid_ui.ext.discord.testing import StagedUI, stage
from squid_ui.testing import find_all
from tests.support.catalogue import catalogue_name
from tests.support.discord import FakeClient, serve
from tests.support.grants import grants
from tests.support.services import bot_application
from tests.unit.suggestions.test_services import RecordingProvider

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


async def toggle_help(ui: StagedUI[BuildBrowseScreen]) -> None:
    if ui.component._guided is None:
        await ui.press("guided-search")
    await ui.press("search-help")


async def pick_sort(ui: StagedUI[BuildBrowseScreen], sort: str, monkeypatch: pytest.MonkeyPatch) -> None:
    if ui.component._guided is None:
        await ui.press("guided-search")
    assert ui.component._guided is not None
    if ui.component._guided.sort_picker is None:
        provider = RecordingProvider((Candidate.create("-width", "Widest"), Candidate.create("width", "Narrowest")))
        suggestions = SuggestionService(
            SuggestionRegistry.of((RegisteredSource("search_sorts", provider),)), actor=AnonymousActor()
        )
        monkeypatch.setattr(
            ui._client,
            "actors",
            SimpleNamespace(resolve=AsyncMock(return_value=UserActor(discord_user_id=1))),
            raising=False,
        )
        serve(ui._client, SimpleNamespace(suggestions=suggestions))
        await ui.press("sort")
    with anyio.fail_after(2):
        while not ui.is_visible("sort-lookup.results"):
            await anyio.sleep(0.01)
    await ui.select("sort-lookup.results", [sort])


@pytest.mark.parametrize("missing", [False, True])
async def test_direct_build_route_rejects_an_unavailable_build(monkeypatch: pytest.MonkeyPatch, missing: bool) -> None:
    screen = _screen(initial_id=None, status=BuildStatus.PENDING, personal=False)
    assert screen._statuses == {BuildStatus.APPROVED}
    if missing:
        cast(AsyncMock, screen._client.current_application().build_queries.get).return_value = None
    monkeypatch.setattr(BuildBrowseScreen, "create", AsyncMock(return_value=screen))
    with pytest.raises(ScreenUnavailable):
        await BuildBrowseScreen.open_detail.function(BuildBrowseScreen, Mock(spec=sd.Request), build_id=7)


async def test_public_detail_rechecks_visibility_before_rendering() -> None:
    async with stage(_screen(status=BuildStatus.PENDING, personal=False)) as ui:
        assert "Build #7" not in ui.texts()
        assert "-# That build is no longer available." in ui.texts()


async def test_public_schematic_button_opens_a_personal_screen() -> None:
    screen = _screen(personal=False, schematics_available=True)
    await screen.on_load()
    assert screen._selected is not None
    detail = cast(_BuildDetail, screen._selected.detail_content.value)
    request = Mock(spec=sd.Request, client=screen._client)
    await detail._toggle_schematics(Mock(context=request))
    request.respond.assert_awaited_once()
    child = request.respond.await_args.args[0]
    assert child.__response_spec__.audience == "personal"
    assert not detail._show_schematics
    async with stage(child) as ui:
        assert ui.is_visible("schematic-download")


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


@pytest.mark.parametrize("entry", ["catalogue", "direct", "search"])
async def test_sort_keeps_the_focused_build_on_its_new_page(entry: str, monkeypatch: pytest.MonkeyPatch) -> None:
    screen = _screen(initial_id=7 if entry == "direct" else None)
    service = cast(AsyncMock, screen._client.current_application().search)
    hit = BuildSearchHit("7", catalogue_name("Door 7"), "approved")
    service.search.return_value = SearchPage((hit,), total=1, next=None, prev=None)
    async with stage(screen) as ui:
        if entry == "catalogue":
            await ui.select("builds.open", ["7"])
        elif entry == "search":
            await submit_search(ui, "door")
            await ui.select("search.open", ["build:7"])
        assert "Build #7" in ui.texts()

        service.search.return_value = SearchPage(
            (BuildSearchHit("9", catalogue_name("Door 9"), "approved"), hit),
            total=17,
            next=None,
            prev=PageAnchor(offset=0),
            offset=15,
        )
        await pick_sort(ui, "-width", monkeypatch)

        request: SearchRequest = service.search.call_args.args[0]
        assert request.anchor == SearchResultAnchor("build", "7")
        assert "Build #7" in ui.texts()
        assert screen._results is not None
        assert screen._results.request.offset == 15
        assert screen._results.request.anchor is None
        calls = service.search.await_count
        await pick_sort(ui, "-width", monkeypatch)
        assert service.search.await_count == calls
        await ui.press("search.back")
        assert ui.is_visible("search.open")
        assert screen._results.request.offset == 15
        ui.assert_within_limits()


@pytest.mark.parametrize(("submitter_account_id", "editable"), [(1, True), (2, False)])
async def test_only_the_submitter_or_an_editor_gets_edit(submitter_account_id: int, editable: bool) -> None:
    async with stage(_screen(submitter_account_id=submitter_account_id)) as ui:
        await ui.press("more-actions")
        assert ui.is_visible(selector='Button[custom_id="ui:/builds/7/edit"]') is editable


@pytest.mark.parametrize("action", ["approve", "reject"])
async def test_review_confirmation_can_open_and_cancel(action: str) -> None:
    async with stage(_screen(status=BuildStatus.PENDING)) as ui:
        await ui.press(action)

        heading = f"## {action.title()} build #7?"
        assert heading in ui.texts()

        await ui.press("build-review.cancel")

        assert heading not in ui.texts()
        assert ui.is_visible(action)


async def test_each_credit_opens_its_creator_page_or_searches_its_name() -> None:
    owner = uuid4()
    accounts = AsyncMock(spec=AccountService)
    accounts.credit_owners.return_value = {0: owner}
    screen = _screen(
        credits=[Credit(name="Notch"), Credit(name="Jeb", role=CreditRole.LAYOUT)],
        accounts=cast(AccountService, accounts),
    )
    await screen.on_load()
    assert screen._selected is not None
    detail = cast(_BuildDetail, screen._selected.detail_content.value)
    await detail.projection.resolve()

    (creators,) = find_all(detail.render(), sl.semantic.Choices, key="creators")
    assert [
        (Text(choice.label).resolve(), Text(choice.description or "").resolve()) for choice in creators.choices
    ] == [
        ("Notch", "Open creator page"),
        ("Jeb (layout)", "Builds credited to this name"),
    ]

    router = Mock(resolve=Mock(return_value="match"), dispatch=AsyncMock())
    event = Mock(selected=("0",), context=Mock(client=Mock(ui_router=router)))
    state = detail.projection.status
    assert isinstance(state, sl.resources.Ready)
    assert state.value is not None
    build, _, _, owners, _ = state.value
    await _open_credit(build.credits, owners, event)

    router.resolve.assert_called_once_with(f"/creators/{owner}")
    router.dispatch.assert_awaited_once()


@pytest.mark.parametrize("newer", [False, True])
async def test_detail_navigation_uses_id_anchors_and_preserves_visibility(newer: bool) -> None:
    screen = _screen()
    queries = cast(AsyncMock, screen._client.current_application().build_queries)
    queries.list_page.return_value = Page(
        items=(Door(id=8 if newer else 6, submission_status=BuildStatus.APPROVED),),
        total=20,
        next=None,
        prev=None,
    )
    async with stage(screen) as ui:
        await ui.press("linked-build.item-previous" if newer else "linked-build.item-next")
        assert f"Build #{8 if newer else 6}" in ui.texts()
        queries.list_page.assert_awaited_once_with(
            statuses=frozenset({BuildStatus.APPROVED, BuildStatus.PENDING}),
            sort=BuildListSort.ID,
            selector=PageSelector(cursor=PageCursor(BuildListSort.ID, 7, 7, backward=newer)),
            page_size=1,
        )


async def test_list_selection_and_return_keep_the_list_available() -> None:
    screen = _screen(initial_id=None)
    queries = cast(AsyncMock, screen._client.current_application().build_queries)
    build = Door(id=7, submission_status=BuildStatus.APPROVED, width=3, height=4)
    queries.list_entries.return_value = Page(items=(listed(build),), total=1, next=None, prev=None)
    async with stage(screen) as ui:
        assert any(text.endswith("\n\u200b\u30003 x 4 x ?") for text in ui.texts())
        await ui.select("builds.open", ["7"])
        assert "Build #7" in ui.texts()
        await ui.press("builds.back")
        assert "## Build catalogue" in ui.texts()
        assert ui.is_visible("builds.open")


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


async def test_record_tools_load_on_request_and_return_to_builds() -> None:
    records = AsyncMock(spec=RecordService)
    records.gaps.return_value = ()
    records.title_gaps.return_value = ()
    tools = RecordsScreen(FakeClient.serving(bot_application(records=records)), grants=grants(RECORD_ENTRY_INSPECT))
    async with stage(_screen(initial_id=None, record_tools=tools)) as ui:
        records.gaps.assert_not_awaited()
        await ui.press("record-tools")
        records.gaps.assert_awaited_once()
        assert "## Records missing evidence" in ui.texts()
        assert "Every active record has the evidence it needs." in ui.texts()
        ui.assert_within_limits()
        await ui.press("all-builds")
        assert "## Build catalogue" in ui.texts()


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


async def test_record_versions_filter_browse_and_search() -> None:
    records = AsyncMock(spec=PublicRecordQueryService)

    async def list_page(*, filters: RecordListFilters, **kwargs: object) -> Page[PublicRecordSummary]:
        version_scope = filters.version_scope
        current = version_scope is RecordVersionShortcut.UP_TO_DATE
        record = _summary(
            1,
            catalogue_name("Fastest piston door" if current else "Smallest piston door"),
            criterion=RecordCriterion.FASTEST if current else RecordCriterion.SMALLEST,
            release=RecordRelease(7, 1, 21, 7) if current else None,
        )
        return Page(items=(record,), total=1, next=None, prev=None)

    records.list_page.side_effect = list_page
    screen = _screen(initial_id=None, records=records, initial_records=True)
    service = cast(AsyncMock, screen._client.current_application().search)
    async with stage(screen) as ui:
        assert "• Smallest piston door\n\u200b\u3000\\#7" in ui.texts()
        assert ui.control("all_time").payload["style"] == 3
        await ui.press("up_to_date")
        assert "• Fastest piston door\n\u200b\u3000\\#7" in ui.texts()
        assert ui.control("up_to_date").payload["style"] == 3
        await ui.press("fastest")
        request = service.search.call_args.args[0]
        assert request.parsed_query.normalized == "version_scope:up_to_date AND criterion:fastest"
        await ui.press("all_time")
        request = service.search.call_args.args[0]
        assert request.parsed_query.normalized == "criterion:fastest AND version_scope:all_time"
        assert ui.control("all_time").payload["style"] == 3
        ui.assert_within_limits()


async def test_record_toggles_preserve_text_and_sort_and_can_be_combined_or_removed() -> None:
    screen = _screen(initial_id=None)
    screen._mode = "records"
    service = cast(AsyncMock, screen._client.current_application().search)
    async with stage(screen) as ui:
        await submit_search(ui, 'title:"vault door"', "-created_at")
        await ui.press("smallest")
        assert ui.control("smallest").payload["style"] == 3
        await ui.press("fastest")
        request = service.search.call_args.args[0]
        assert request.query == 'title:"vault door" AND (criterion:fastest OR criterion:smallest)'
        assert request.sort is not None
        assert request.sort.field == "created_at"
        assert screen._guided is not None
        assert screen._query == screen._guided.query
        assert screen._query.text == request.query
        assert screen._sort == "-created_at"
        await submit_search(ui, request.query, "-created_at")
        assert service.search.call_args.args[0].query == request.query
        await ui.press("smallest")
        assert ui.control("smallest").payload["style"] == 2
        assert service.search.call_args.args[0].query == 'title:"vault door" AND criterion:fastest'
        await ui.press("fastest")
        assert service.search.call_args.args[0].query == 'title:"vault door"'
        ui.assert_within_limits()


async def test_failed_toggle_keeps_the_previous_selection_and_results() -> None:
    screen = _screen(initial_id=None)
    screen._mode = "records"
    async with stage(screen) as ui:
        await ui.press("smallest")
        original_results = screen._results
        cast(AsyncMock, screen._client.current_application().search).search.side_effect = RuntimeError(
            "search unavailable"
        )
        await ui.press("fastest")
        assert screen._query.text == "criterion:smallest"
        assert screen._results is original_results
        assert ui.control("smallest").payload["style"] == 3
        assert ui.control("fastest").payload["style"] == 2


@pytest.mark.parametrize("records", [False, True])
async def test_search_reference_runs_examples_and_exposes_more_than_modal_hints(records: bool) -> None:
    screen = _screen(initial_id=None)
    screen._mode = "records" if records else "builds"
    async with stage(screen) as ui:
        await toggle_help(ui)
        assert ui.has_text(r"fastest\_smallest" if records else "completion_at")
        if records:
            assert ui.has_text("volume<=100 opening_time<=10gt")
        await ui.press("search-reference.syntax")
        assert ui.has_text("leaves matches out")
        ui.assert_within_limits()
        await ui.press("search-reference.examples")
        ui.assert_within_limits()
        await ui.press("example-0")
        assert ("## Records · Fastest" if records else "## Search results") in ui.texts()
        assert "## Search help" not in ui.texts()
        if records:
            assert ui.control("fastest").payload["style"] == 3
        assert screen._query.text == (
            "kind:door AND criterion:fastest AND version_scope:all_time AND door_height>=3"
            if records
            else "door AND width<=5 AND height<=6"
        )


async def test_older_loads_pending_builds_as_the_clicker(monkeypatch: pytest.MonkeyPatch) -> None:
    screen = _screen(initial_id=None)
    queries = cast(AsyncMock, screen._client.current_application().build_queries)
    viewer = UserActor(account_id=1, discord_user_id=1)

    async def page(*, statuses: frozenset[BuildStatus], selector: PageSelector, page_size: int) -> Page[ListedBuild]:
        assert BuildStatus.PENDING in statuses
        invocation_context().with_actor(viewer)
        offset = selector.offset or 0
        return Page(
            tuple(
                listed(Door(id=i, submission_status=BuildStatus.PENDING))
                for i in range(16 - offset, max(0, 16 - offset - page_size), -1)
            ),
            total=16,
            next=None if offset else PageAnchor(offset=page_size),
            prev=PageAnchor(offset=0) if offset else None,
        )

    queries.list_entries.side_effect = page
    config = sd.Config(defaults=HOST_DEFAULTS.replace(interaction_scope=discord_interaction_scope))
    async with stage(screen, config=config) as ui:
        monkeypatch.setattr(
            ui.interaction.client, "actors", Mock(resolve=AsyncMock(return_value=viewer)), raising=False
        )
        assert ui.control("builds.next").label == "Older"
        gateway = ActingContext.worker("discord.gateway")
        with current_acting_context.set(gateway):
            await ui.press("builds.next")
            assert current_acting_context.get() is gateway
        assert ui.control("builds.seek.jump").label == "2 / 2"
        assert [option["value"] for option in ui.control("builds.open").payload["options"]] == ["1"]


async def test_catalogue_jump_form_requests_the_numbered_build_page() -> None:
    screen = _screen(initial_id=None)
    queries = cast(AsyncMock, screen._client.current_application().build_queries)

    async def page(*, statuses: frozenset[BuildStatus], selector: PageSelector, page_size: int) -> Page[ListedBuild]:
        assert BuildStatus.APPROVED in statuses
        offset = selector.offset or 0
        return Page(
            items=tuple(
                listed(Door(id=index + 1, submission_status=BuildStatus.APPROVED))
                for index in range(offset, offset + page_size)
            ),
            total=400,
            next=PageAnchor(offset=offset + page_size) if offset + page_size < 400 else None,
            prev=PageAnchor(offset=max(0, offset - page_size)) if offset else None,
        )

    queries.list_entries.side_effect = page
    async with stage(screen) as ui:
        form = await ui.press("builds.seek.jump", expect="form")
        await form.submit({"page": "13"})
        assert queries.list_entries.await_args.kwargs["selector"] == PageSelector(offset=180)
        assert ui.control("builds.seek.jump").payload["label"] == "13 / 27"
        ui.assert_within_limits()


async def test_schematic_conversion_separates_releases_from_maintenance() -> None:
    async with stage(_screen(schematics_available=True)) as ui:
        await ui.press("schematic-tools")
        form = await ui.press("convert", expect="form")
        assert {
            getattr(item, "custom_id", None) for item in form.modal.walk_children() if hasattr(item, "custom_id")
        } == {
            "format",
        }
        for key in ("schematic-download", "schematic-render", "schematic-info"):
            assert ui.is_visible(key)
        assert ui.is_visible("convert-version")
        maintenance = await ui.press("conversion-maintenance", expect="form")
        assert {
            getattr(item, "custom_id", None) for item in maintenance.modal.walk_children() if hasattr(item, "custom_id")
        } == {
            "format",
            "data_version",
        }
