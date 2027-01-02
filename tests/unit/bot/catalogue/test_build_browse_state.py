"""Build browser actions participate in the UI's state transactions."""

from collections.abc import Sequence
from datetime import UTC, datetime
from typing import cast
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import discord
import pytest

import squid_ui as ui
from squid.bot.catalogue.browse import BuildBrowseScreen
from squid.bot.catalogue.build_feedback import BuildReportScreen
from squid.bot.catalogue.records import RecordsScreen
from squid.bot.catalogue.search.clauses import CatalogueQuery
from squid.core.accounts.application import AccountService
from squid.core.actors import UserActor
from squid.core.builds.application import BuildListSort, BuildQueryService
from squid.core.builds.application.queries import CatalogueBuildRow
from squid.core.builds.domain import BuildStatus, Credit
from squid.core.builds.domain.models import BuildKind
from squid.core.builds.models import Build, Door
from squid.core.catalogue.domain.titles import CatalogueName
from squid.core.collections.listing_filters import BuildsFilter
from squid.core.collections.saved_filters import SavedFilterDetail
from squid.core.creators.application.services import CreatorService
from squid.core.pagination import Page, PageAnchor
from squid.core.permissions.domain.catalogue import (
    BUILD_SUBMISSION_APPROVE,
    BUILD_SUBMISSION_CREATE,
    BUILD_SUBMISSION_REJECT,
    BUILD_SUBMISSION_VIEW_PENDING,
)
from squid.core.records.application import PublicRecordQueryService
from squid.core.records.application.read_models import PublicRecordSummary, RecordPage
from squid.core.records.application.results import RecordStatus
from squid.core.records.domain import RecordCriterion
from squid.core.records.domain.models import RecordRelease
from squid.core.schematics.application import SchematicService
from squid.core.search.application import SearchService
from squid.core.search.application.fields import DEFAULT_FIELD_REGISTRY
from squid.core.search.application.parser import SearchQueryParser
from squid.core.search.application.positions import CataloguePositions
from squid.core.search.application.results import BuildSearchHit, RecordSearchHit, SearchPage
from squid.core.search.domain import BuildQuery, RecordQuery, SearchMode, SearchRequest, SearchScope
from squid_reactivity.topics import LocalTopicBus
from squid_ui.ext.discord import Request
from squid_ui.ext.discord.native_items import OverflowItem
from squid_ui.ext.discord.target_types import ComponentsV2Target
from squid_ui.ext.discord.testing import stage
from tests.support.catalogue import catalogue_name
from tests.support.discord import FakeClient
from tests.support.grants import grants
from tests.support.services import bot_application
from tests.unit.bot.catalogue.test_guided_search import serve_suggestions

pytestmark = pytest.mark.usefixtures("discord_screen_context")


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
        category_name=name,
        series_id=1,
        series_name=name,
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
    creators: CreatorService | None = None,
    search: SearchService | None = None,
    saved_filters: Sequence[SavedFilterDetail] = (),
    positions: CataloguePositions | None = None,
) -> BuildBrowseScreen:
    build = Door(id=7, submission_status=status, submitter_account_id=submitter_account_id)
    build.credits = credits or []
    queries = AsyncMock(spec=BuildQueryService)
    queries.iterations.return_value = ((), ())
    queries.get.return_value = build
    queries.semantic.return_value = build
    queries.list_page.return_value = Page(items=(build,), total=1, next=None, prev=None)
    queries.list_catalogue_rows.return_value = Page(
        items=(CatalogueBuildRow.from_build(build),), total=1, next=None, prev=None
    )
    default_search = AsyncMock(spec=SearchService)
    default_search.fields.return_value = DEFAULT_FIELD_REGISTRY
    default_search.search.return_value = SearchPage(hits=(), total=0, next=None, prev=None)
    if records is None:
        records = AsyncMock(spec=PublicRecordQueryService)
        records.list_page.return_value = RecordPage(items=(), total=0, next=None, prev=None)
    schematics = Mock(
        spec=SchematicService, available=schematics_available, videos=Mock(enabled=True) if video_enabled else None
    )

    schematics.featured_for_build.return_value = Mock() if schematic_attached else None

    def render_build(build: Build) -> ui.LayoutNode[ComponentsV2Target, Request]:
        return ui.paragraph(f"Build #{build.id}")

    async def refresh_posts(_build_id: int) -> None:
        pass

    client = FakeClient.serving(
        bot_application(
            build_queries=queries,
            search=search or default_search,
            schematics=schematics,
            public_records=records,
            accounts=AsyncMock(spec=AccountService),
            creators=creators or AsyncMock(spec=CreatorService),
            catalogue_positions=positions or AsyncMock(spec=CataloguePositions),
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
        saved_filters=saved_filters,
    )


async def test_public_detail_rechecks_visibility_before_rendering() -> None:
    async with stage(_screen(status=BuildStatus.PENDING, personal=False)) as staged:
        assert "Build #7" not in staged.texts()
        assert "-# That build is no longer available." in staged.texts()


@pytest.mark.parametrize("records", [False, True], ids=["build", "record"])
async def test_search_opens_full_build_and_preserves_results(records: bool, monkeypatch: pytest.MonkeyPatch) -> None:
    creators = AsyncMock(spec=CreatorService)
    creators.get_public_profile.return_value.name = "Alice"
    screen = _screen(initial_id=None, initial_records=records, schematics_available=True, creators=creators)
    hit = (
        RecordSearchHit("record:10", catalogue_name("Fastest door", "Java"), 7, "Door", RecordCriterion.FASTEST)
        if records
        else BuildSearchHit("7", catalogue_name("Door"), "approved", "A door")
    )
    service = cast(AsyncMock, screen.client.current_application().search)
    service.search.return_value = SearchPage(hits=(hit,), total=1, next=None, prev=None)
    async with stage(screen) as staged:
        serve_suggestions(staged, monkeypatch, ("search_fields", ()))
        await staged.press("Edit search")
        form = await staged.press("Type a query", expect="form")
        await form.submit({"query": "creator:9d10eb8e-3bd0-44d6-a207-a6a4dc564e58"})
        assert staged.is_visible(selector='Button[label="Creator is Alice"]')
        # Choosing a result opens the full build in one step.
        await staged.select(["Fastest door (Java)" if records else "Door · #7"])

        assert "Build #7" in staged.texts()
        assert staged.is_visible("Schematic")
        report = staged.query('OverflowItem[label="Report"]').one().node
        assert isinstance(report, OverflowItem)
        assert report.custom_id is not None
        match = BuildReportScreen.open.router.resolve(report.custom_id.removeprefix("ui:"))
        assert match.endpoint is BuildReportScreen.open
        opened = await BuildReportScreen.open.function(
            BuildReportScreen, Mock(spec=Request, client=screen.client), **match.arguments
        )
        async with stage(opened) as feedback:
            await feedback.press("Incorrect data", expect="form")
        assert staged.is_visible(selector='OverflowItem[custom_id="ui:/builds/7/versions"]')
        assert not staged.is_visible("Open build")
        staged.assert_within_limits()

        await staged.press("Back")
        assert staged.is_visible(selector="Select")
        assert service.search.await_count == 1


@pytest.mark.parametrize(("submitter_account_id", "editable"), [(1, True), (2, False)])
async def test_only_the_submitter_or_an_editor_gets_edit(submitter_account_id: int, editable: bool) -> None:
    async with stage(_screen(submitter_account_id=submitter_account_id)) as staged:
        assert staged.is_visible(selector='OverflowItem[custom_id="ui:/builds/7/edit"]') is editable


async def test_records_open_holders_and_preserve_the_selected_record() -> None:
    records = AsyncMock(spec=PublicRecordQueryService)
    records.list_page.return_value = RecordPage(
        items=(_summary(1, catalogue_name("Smallest 2x2 door"), holders=(7, 9)),),
        total=1,
        next=None,
        prev=None,
    )
    async with stage(_screen(initial_id=None, records=records, initial_records=True)) as staged:
        staged.assert_within_limits()
        assert "## Records" in staged.texts()
        await staged.press("All criteria")
        await staged.select(["Smallest 2x2 door"])
        await staged.press("Open build #7")
        assert "Build #7" in staged.texts()
        await staged.press("Back")
        assert "## Smallest 2x2 door" in staged.texts()
        assert staged.has_text("Lowest volume")
        assert staged.has_text("Builds sharing this record")
        assert not any("unresolved" in text or "no_candidate" in text for text in staged.texts())
        assert staged.is_visible("Open build #9")
        await staged.press("Builds")
        assert "## Build catalogue" in staged.texts()
        staged.assert_within_limits()


async def test_guided_search_keeps_typed_text_across_tabs(monkeypatch: pytest.MonkeyPatch) -> None:
    service = AsyncMock(spec=SearchService)
    service.fields.return_value = DEFAULT_FIELD_REGISTRY
    service.search.return_value = SearchPage(hits=(), total=0, next=None, prev=None)
    async with stage(_screen(initial_id=None, search=service)) as staged:
        typed = "  door   KIND:door  "
        serve_suggestions(staged, monkeypatch, ("search_fields", ()))
        await staged.press("Edit search")
        form = await staged.press("Type a query", expect="form")
        await form.submit({"query": typed})
        builds = service.search.call_args.args[0]
        assert builds.mode is SearchMode.LEXICAL
        assert builds.scope is SearchScope.BUILDS
        assert isinstance(builds.parsed_query, BuildQuery)
        assert builds.parsed_query.normalized == "door AND kind:door"
        assert builds.query == typed
        assert staged.has_text(typed)

        await staged.press("Records")
        records = service.search.call_args.args[0]
        assert records.scope is SearchScope.RECORDS
        assert isinstance(records.parsed_query, RecordQuery)
        assert records.parsed_query.normalized == "door AND kind:door AND version_scope:all_time"
        assert records.query == typed
        assert staged.has_text("## Records")

        await staged.press("Builds")
        assert staged.has_text("## Search results")
        form = await staged.press("Type a query", expect="form")
        query_input = next(item for item in form.modal.walk_children() if isinstance(item, discord.ui.TextInput))
        assert query_input.default == typed
        staged.assert_within_limits()


async def test_saved_filter_lists_what_the_website_lists_and_gives_the_search_back() -> None:
    chosen = BuildsFilter(opening="3x3", restrictions=("observerless",), sort=BuildListSort.SMALLEST_VOLUME)
    saved = [SavedFilterDetail(uuid4(), f"Filter {index}", chosen, is_default=False) for index in range(50)]
    screen = _screen(initial_id=None, saved_filters=saved)
    listing = cast(AsyncMock, screen.client.current_application().build_queries).list_catalogue_rows
    async with stage(screen) as staged:
        staged.assert_within_limits()
        await staged.select(["Filter 0"])
        assert listing.await_args is not None
        assert listing.await_args.kwargs["filters"] == chosen.criteria()
        assert listing.await_args.kwargs["sort"] is BuildListSort.SMALLEST_VOLUME
        assert listing.await_args.kwargs["statuses"] == {BuildStatus.APPROVED}
        assert not staged.is_visible("Edit search")
        await staged.select(["#7 ?x? Door"])
        assert "Build #7" in staged.texts()
        await staged.press("Back")
        await staged.press("Clear filter")
        assert staged.is_visible("Edit search")
        staged.assert_within_limits()


async def test_an_expired_search_reopens_at_the_same_page_and_build() -> None:
    hits = tuple(BuildSearchHit(str(n), catalogue_name(f"Door {n}"), "approved", "A door") for n in range(1, 31))

    async def search(request: SearchRequest, **_: object) -> SearchPage:
        start, end = request.offset, request.offset + request.page_size
        return SearchPage(
            hits=hits[start:end],
            total=len(hits),
            next=PageAnchor(offset=end) if end < len(hits) else None,
            prev=PageAnchor(offset=start - request.page_size) if start else None,
            offset=start,
        )

    service = AsyncMock(spec=SearchService)
    service.fields.return_value = DEFAULT_FIELD_REGISTRY
    service.search.side_effect = search
    positions = AsyncMock(spec=CataloguePositions)
    screen = _screen(initial_id=None, search=service, positions=positions)
    parser = SearchQueryParser(DEFAULT_FIELD_REGISTRY, scope=SearchScope.BUILDS)
    await screen._run_search(CatalogueQuery.from_text(parser, "Door"), "-title")
    async with stage(screen) as staged:
        await staged.press("Next")
        await staged.select(["Door 20 · #20"])
        root = screen._screen_flow.root
        assert root is not None
        await root.handle_timeout()
    assert screen.resume_at() == BuildBrowseScreen.open_position.bind(position_id=screen._position_id)
    position_id, position = positions.save.await_args.args
    assert position_id == screen._position_id

    reopened = _screen(initial_id=None, search=service)
    await reopened._restore_position(position)
    assert reopened._position == position
    async with stage(reopened) as staged:
        assert "Build #7" in staged.texts()
        await staged.press("Back")
        assert staged.has_text("Door 20")
