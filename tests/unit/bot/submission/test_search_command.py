"""How `/search` turns its typed options into a search request."""

from dataclasses import dataclass, replace
from inspect import unwrap
from types import SimpleNamespace
from typing import Any, cast, override
from unittest.mock import AsyncMock, patch

import discord
import pytest

import squid_ui as sl
from squid.bot.catalogue.browse import BuildBrowseScreen
from squid.bot.catalogue.search.entry import SearchTarget
from squid.bot.catalogue.search.results import SearchScreen, _highlighted, _result_description, _result_label
from squid.bot.submission import cog as submission_cog
from squid.bot.submission.cog import BuildCommands, SearchModeChoice
from squid.core.builds.application import BuildQueryService
from squid.core.builds.application.queries import PublicBuildCreator
from squid.core.builds.domain import BuildStatus
from squid.core.builds.models import Build, Door
from squid.core.errors import ValidationError
from squid.core.pagination import PageAnchor
from squid.core.records.application import PublicRecordQueryService
from squid.core.records.application.metrics import MetricUnit, RecordHolderSummary, RecordMetric
from squid.core.records.domain import RecordCriterion
from squid.core.search.application import SearchService
from squid.core.search.application.fields import DEFAULT_FIELD_REGISTRY, FieldRegistry
from squid.core.search.application.results import BuildSearchHit, RecordSearchHit, SearchPage
from squid.core.search.domain import (
    FieldMatch,
    SearchEvidence,
    SearchMode,
    SearchRequest,
    SearchScope,
    SearchText,
    SortDirection,
)
from squid.core.search.domain.fields import FieldDefinition, FieldType
from squid.runtime import BotApplication
from squid_i18n import source_text
from squid_ui.ext.discord.testing import stage
from tests.support.catalogue import catalogue_name
from tests.support.discord import FakeClient, make_command_interaction, serve
from tests.support.services import bot_application
from tests.support.settings import RuntimeSettingsStub
from tests.unit.bot.catalogue.test_build_browse_state import _screen, submit_search

pytestmark = pytest.mark.usefixtures("discord_screen_context")


class RecordingSearch(SearchService):
    """A search service that keeps the request it was handed."""

    def __init__(self, registry: FieldRegistry = DEFAULT_FIELD_REGISTRY) -> None:
        self.requests: list[SearchRequest] = []
        self.registry = registry
        self.field_reads = 0

    @override
    async def fields(self) -> FieldRegistry:
        self.field_reads += 1
        return self.registry

    @override
    async def search(self, request: SearchRequest, *, registry: FieldRegistry | None = None) -> SearchPage:
        self.requests.append(request)
        return SearchPage(hits=(), total=0, next=None, prev=None)


class BuildQueryRecorder(BuildQueryService):
    def __init__(self) -> None:
        pass

    @override
    async def get(self, build_id: int) -> Build | None:
        return None


class SettingsRecorder(RuntimeSettingsStub):
    @override
    async def get_locale(self, server_id: int) -> str | None:
        return None


@dataclass
class CogBot:
    application: BotApplication

    def __post_init__(self) -> None:
        serve(self, self.application)


def _cog(search: RecordingSearch) -> BuildCommands[Any]:
    cog = BuildCommands.__new__(BuildCommands)
    cog.bot = cast(
        Any,
        CogBot(
            application=bot_application(settings=SettingsRecorder(), build_queries=BuildQueryRecorder(), search=search)
        ),
    )
    return cog


async def _run(cog: BuildCommands[Any], **kwargs: Any) -> BuildBrowseScreen | SearchScreen:
    async def create(
        request: Any, *, initial_records: bool = False, restore_preferences: bool = True
    ) -> BuildBrowseScreen:
        assert not restore_preferences
        return _screen(
            initial_id=None,
            records=AsyncMock(spec=PublicRecordQueryService),
            initial_records=initial_records,
            search=cog.bot.application.search,
        )

    with patch.object(BuildBrowseScreen, "create", side_effect=create):
        request = cast(
            Any, SimpleNamespace(client=cog.bot, interaction=None, guild=object(), audience="public", defer=AsyncMock())
        )
        result = await unwrap(cast(Any, BuildCommands).search_records.callback)(cog, request, **kwargs)
    target = kwargs.get("scope", SearchTarget.builds)
    assert isinstance(
        result, BuildBrowseScreen if target in (SearchTarget.builds, SearchTarget.records) else SearchScreen
    )
    return result


async def test_a_descending_sort_suggestion_survives_the_trip() -> None:
    """Autocomplete emits signed sort fields; parse -width into a field and descending direction."""
    search = RecordingSearch()

    await _run(_cog(search), query="doors", sort="-width")

    assert search.field_reads == 1
    sort = search.requests[0].sort
    assert sort is not None
    assert (sort.field, sort.direction) == ("width", SortDirection.DESCENDING)


async def test_an_ascending_sort_needs_no_punctuation() -> None:
    search = RecordingSearch()

    await _run(_cog(search), query="doors", sort="width")

    sort = search.requests[0].sort
    assert sort is not None
    assert (sort.field, sort.direction) == ("width", SortDirection.ASCENDING)


@pytest.mark.parametrize(
    ("guild_id", "channel", "guild_install", "private", "external_apps", "expected"),
    [
        (None, None, False, None, False, "private"),
        (None, discord.ChannelType.private, False, None, False, "private"),
        (None, discord.ChannelType.group, False, None, False, "private"),
        (100, None, False, None, True, "private"),
        (100, None, False, False, False, "private"),
        (100, None, False, False, True, "public"),
        (100, None, True, None, False, "public"),
        (100, None, True, True, True, "private"),
    ],
)
async def test_search_chooses_audience_before_loading(
    guild_id: int | None,
    channel: discord.ChannelType | None,
    guild_install: bool,
    private: bool | None,
    external_apps: bool,
    expected: str,
) -> None:
    interaction = make_command_interaction(
        discord.Client(intents=discord.Intents.none()),
        name="search",
        guild_id=guild_id,
        private_channel=channel,
        guild_install=guild_install,
        user_install=True,
        permissions=discord.Permissions(send_messages=True, use_external_apps=external_apps).value,
    )
    request = SimpleNamespace(
        interaction=interaction,
        defer=AsyncMock(),
        client=SimpleNamespace(contextual_searches=SimpleNamespace(handle_command=AsyncMock(return_value=False))),
    )
    # SimCord can reload the extension after this test module imports BuildCommands.
    with patch.object(submission_cog, "open_search", new_callable=AsyncMock):
        await unwrap(cast(Any, BuildCommands).search_records.callback)(
            _cog(RecordingSearch()), request, query="doors", private=private
        )
    request.defer.assert_awaited_once_with(expected)


@pytest.mark.parametrize("query", [None, "5x5"])
async def test_records_defers_before_loading_a_query(query: str | None) -> None:
    request = SimpleNamespace(defer=AsyncMock(), interaction=None)

    async def search(*args: object, **kwargs: object) -> object:
        request.defer.assert_awaited_once_with("public")
        return object()

    with (
        patch.object(BuildBrowseScreen, "create_search", side_effect=search) as queried,
        patch.object(BuildBrowseScreen, "create", new_callable=AsyncMock) as browse,
    ):
        await unwrap(cast(Any, BuildCommands).records_workspace.callback)(_cog(RecordingSearch()), request, query)
    if query is None:
        request.defer.assert_awaited_once_with("public")
        browse.assert_awaited_once_with(request, initial_records=True)
    else:
        queried.assert_awaited_once_with(request, query=query, records=True)


async def test_no_sort_option_leaves_relevance_ordering_alone() -> None:
    search = RecordingSearch()

    await _run(_cog(search), query="doors")

    assert search.requests[0].scope is SearchScope.BUILDS
    assert search.requests[0].sort is None
    assert search.requests[0].mode is SearchMode.LEXICAL
    assert search.requests[0].group_by_build


@pytest.mark.parametrize(
    ("query", "title"),
    [
        ("smallest 5x5", "smallest"),
        ("fastest 5x5", "fastest"),
        ("smallest fastest 5x5", "smallest_fastest"),
        ("FASTEST smallest 5x5", "fastest_smallest"),
        ("criterion:smallest 5x5", "smallest"),
    ],
)
async def test_record_title_search_defaults_to_the_records_tab(query: str, title: str) -> None:
    search = RecordingSearch()

    screen = await _run(_cog(search), query=query)

    assert isinstance(screen, BuildBrowseScreen)
    assert screen._mode == "records"
    assert search.requests[0].scope is SearchScope.RECORDS
    assert search.requests[0].query == query
    assert screen._query.parsed.normalized == f"criterion:{title} AND 5x5"
    async with stage(screen) as ui:
        ui.assert_within_limits()


@pytest.mark.parametrize("query", ['"smallest" 5x5', "5x5 smallest", "title:smallest 5x5"])
async def test_literal_record_words_keep_the_builds_tab(query: str) -> None:
    search = RecordingSearch()

    screen = await _run(_cog(search), query=query)

    assert isinstance(screen, BuildBrowseScreen)
    assert screen._mode == "builds"
    assert search.requests[0].scope is SearchScope.BUILDS


async def test_explicit_build_scope_overrides_the_record_title_filter() -> None:
    search = RecordingSearch()

    screen = await _run(_cog(search), query="smallest 5x5", scope=SearchTarget.builds)

    assert isinstance(screen, BuildBrowseScreen)
    assert screen._mode == "builds"
    assert search.requests[0].scope is SearchScope.BUILDS


async def test_explicit_record_scope_expands_shorthand_without_status_filter() -> None:
    search = RecordingSearch()

    screen = await _run(_cog(search), query="smallest 5x5", scope=SearchTarget.records)

    assert isinstance(screen, BuildBrowseScreen)
    assert search.requests[0].query == "smallest 5x5"
    assert screen._query.parsed.normalized == "criterion:smallest AND 5x5"


async def test_records_remain_an_explicit_search_target() -> None:
    search = RecordingSearch()

    await _run(_cog(search), query="kind:door", scope=SearchTarget.records)

    assert search.requests[0].scope is SearchScope.RECORDS
    assert search.requests[0].query == "kind:door"
    assert not search.requests[0].group_by_build


async def test_a_sort_of_only_a_minus_sign_is_a_user_error() -> None:
    """`SearchSort.parse` rejects it as invalid input rather than inventing a field."""
    with pytest.raises(ValidationError):
        await _run(_cog(RecordingSearch()), query="doors", sort="-")


async def test_a_tags_target_narrows_the_query_for_you() -> None:
    search = RecordingSearch()

    await _run(_cog(search), query="lacing", scope=SearchTarget.patterns)

    request = search.requests[0]
    assert request.scope is SearchScope.METADATA
    assert request.query == "kind:pattern (lacing)"


async def test_a_tags_target_alone_lists_that_tags() -> None:
    search = RecordingSearch()

    await _run(_cog(search), query="  ", scope=SearchTarget.restrictions)

    assert search.requests[0].query == "kind:restriction"


async def test_the_users_text_is_parenthesised_so_or_cannot_escape() -> None:
    """`kind:pattern a OR b` would parse as `(kind:pattern AND a) OR b`."""
    search = RecordingSearch()

    await _run(_cog(search), query="a OR b", scope=SearchTarget.patterns)

    assert search.requests[0].query == "kind:pattern (a OR b)"


async def test_a_plain_target_leaves_the_query_untouched() -> None:
    search = RecordingSearch()

    await _run(_cog(search), query="a OR b", scope=SearchTarget.everything)

    assert search.requests[0].scope is SearchScope.ALL
    assert search.requests[0].query == "a OR b"


@pytest.mark.parametrize("query", ["", "   ", "door OR kind:extender"])
async def test_record_search_does_not_add_a_status_filter(query: str) -> None:
    search = RecordingSearch()
    screen = await _run(_cog(search), query=query, scope=SearchTarget.records)
    assert isinstance(screen, BuildBrowseScreen)
    assert screen._query.text == search.requests[0].query == query


@pytest.mark.parametrize("scope", [SearchTarget.builds, SearchTarget.records])
async def test_smart_search_and_sort_survive_editing_the_catalogue_query(scope: SearchTarget) -> None:
    search = RecordingSearch()
    screen = await _run(_cog(search), query="door", scope=scope, mode=SearchModeChoice.smart, sort="-width")
    assert isinstance(screen, BuildBrowseScreen)
    assert search.requests[0].mode is SearchMode.SEMANTIC
    assert screen._results is not None
    assert screen._results._build_detail is not None
    async with stage(screen) as ui:
        await submit_search(ui, "kind:door", "-height")
        assert search.requests[-1].mode is SearchMode.SEMANTIC
        assert search.requests[-1].sort is not None
        assert search.requests[-1].sort.field == "height"
        assert search.requests[-1].sort.direction is SortDirection.DESCENDING
        assert search.requests[-1].scope is (
            SearchScope.RECORDS if scope is SearchTarget.records else SearchScope.BUILDS
        )
        ui.assert_within_limits()


@pytest.mark.parametrize("scope", [SearchTarget.builds, SearchTarget.records])
async def test_registered_fields_survive_opening_the_catalogue(scope: SearchTarget) -> None:
    registry = FieldRegistry(
        (
            *DEFAULT_FIELD_REGISTRY.definitions,
            FieldDefinition("custom_flag", FieldType.BOOLEAN, scopes=frozenset({SearchScope(scope.value)})),
        )
    )
    search = RecordingSearch(registry)
    screen = await _run(_cog(search), query="custom_flag:true", scope=scope)
    assert isinstance(screen, BuildBrowseScreen)
    async with stage(screen) as ui:
        assert "custom_flag:true" in screen._query.text
        assert search.requests[0].query == screen._query.text
        await ui.press("guided-search")
        ui.control("edit-0")
        ui.assert_within_limits()


async def test_search_jump_form_preserves_the_query_and_fetches_the_requested_page() -> None:
    class PagedSearch(RecordingSearch):
        @override
        async def search(self, request: SearchRequest, *, registry: FieldRegistry | None = None) -> SearchPage:
            self.requests.append(request)
            return SearchPage(
                hits=tuple(
                    BuildSearchHit(str(index), catalogue_name(f"Door {index}"), "confirmed")
                    for index in range(request.offset, request.offset + request.page_size)
                ),
                total=200,
                next=PageAnchor(offset=request.offset + request.page_size),
                prev=PageAnchor(offset=request.offset - request.page_size) if request.offset else None,
            )

    service = PagedSearch()
    request = SearchRequest("door width:2", page_size=5)
    screen = SearchScreen(FakeClient.serving(bot_application(search=service)), request, await service.search(request))
    async with stage(screen) as ui:
        form = await ui.press_for_form("search.seek.jump")
        await form.submit({"page": "37"})
        assert service.requests[-1].offset == 180
        assert service.requests[-1].query == request.query
        assert screen.request.offset == 180
        assert any("Door 180" in text for text in ui.texts())
        ui.assert_within_limits()


@pytest.mark.parametrize("count", [2, 6])
async def test_long_search_titles_fit_picker_controls_and_timeout(count: int) -> None:
    # Small result sets become buttons (80 characters); larger sets become selects (100).
    title = "A very elaborate redstone door " * 5
    page = SearchPage(
        hits=tuple(BuildSearchHit(str(index), catalogue_name(title), "confirmed") for index in range(count)),
        total=count,
        next=None,
        prev=None,
    )
    screen = SearchScreen(FakeClient.serving(bot_application(search=RecordingSearch())), SearchRequest("door"), page)
    async with stage(screen) as ui:
        assert any(title in text for text in ui.texts())
        ui.assert_within_limits()
        await ui.root.handle_timeout()
        ui.assert_within_limits()


def grouped_build() -> BuildSearchHit:
    return BuildSearchHit(
        "42",
        catalogue_name("2x2 Seamless Door"),
        "confirmed",
        evidence=SearchEvidence((FieldMatch("title", "2x2 Seamless Door", ((0, 3),)),)),
        records=(
            RecordSearchHit(
                "result:1",
                catalogue_name("Smallest 2x2 Door", "Java Edition"),
                42,
                "2x2 Seamless Door",
                RecordCriterion.SMALLEST,
                holder_build_ids=(42, 57),
                metrics={"volume": RecordMetric.render(48, MetricUnit.BLOCKS)},
                evidence=SearchEvidence(
                    (
                        FieldMatch("title", "Smallest 2x2 Door (Java Edition)", ((9, 12),)),
                        FieldMatch("title", "Smallest 2x2 Door", ((9, 12),)),
                    )
                ),
            ),
            RecordSearchHit(
                "result:2",
                catalogue_name("Fastest 2x2 Door", "Java Edition"),
                42,
                "2x2 Seamless Door",
                RecordCriterion.FASTEST,
                holder_build_ids=(42,),
                metrics={"opening_time": RecordMetric.render(4, MetricUnit.GAME_TICKS)},
            ),
        ),
    )


def test_record_result_summarizes_tied_holders() -> None:
    record = replace(
        grouped_build().records[0],
        holders=(
            RecordHolderSummary(
                42,
                catalogue_name("Seamless Door"),
                (PublicBuildCreator("Alice", None), PublicBuildCreator("Bob", None)),
                None,
            ),
            RecordHolderSummary(57, catalogue_name("Flush Door"), (PublicBuildCreator("Casey", None),), None),
        ),
    )
    description = source_text(_result_description(record, SearchRequest("smallest")), format="plain")
    assert description.splitlines() == [
        "Smallest 2x2 Door (Java Edition)",
        "\u200b\u300048 blocks · 2 builds share this record",
    ]


def test_frontier_summary_counts_distinct_builds() -> None:
    record = replace(grouped_build().records[0], criterion=RecordCriterion.FRONTIER)
    description = source_text(_result_description(record, SearchRequest("frontier")), format="plain")
    assert description.splitlines()[-1].strip().endswith("2 builds on the frontier")


def test_record_shows_credit_and_highlights_the_criterion_once() -> None:
    record = replace(
        grouped_build().records[0],
        holder_build_ids=(42,),
        holders=(RecordHolderSummary(42, catalogue_name("Seamless Door"), (PublicBuildCreator("Alice", None),), None),),
        evidence=SearchEvidence((FieldMatch("base_title", "smallest", ((0, 8),)),)),
    )
    request = SearchRequest("criterion:smallest", scope=SearchScope.RECORDS)
    assert source_text(_result_description(record, request), format="markdown").splitlines() == [
        "**Smallest** 2x2 Door (Java Edition)",
        "\u200b\u300048 blocks · Alice",
    ]
    compact = _result_description(record, request, common_criterion=RecordCriterion.SMALLEST)
    assert source_text(compact, format="plain").splitlines() == [
        "2x2 Door (Java Edition)",
        "\u200b\u300048 blocks · Alice",
    ]


def test_a_record_found_through_its_holder_names_the_holder() -> None:
    record = replace(
        grouped_build().records[0],
        evidence=SearchEvidence((FieldMatch("holder_title", "No Furnaces Door", ((3, 11),), 57),)),
    )

    description = source_text(_result_description(record, SearchRequest("furnaces")), format="plain")

    assert "\u200b\u3000↳ Record-holding build #57 No Furnaces Door" in description.splitlines()


def test_a_build_found_by_its_name_shows_the_name_and_marks_close_spellings() -> None:
    hit = replace(
        grouped_build(),
        records=(),
        evidence=SearchEvidence((FieldMatch("name", "hidden enchant table", ((0, 6),), close=True),)),
    )

    description = source_text(
        _result_description(hit, SearchRequest("hiden", scope=SearchScope.BUILDS)), format="plain"
    )

    assert description.splitlines() == [
        "#42 2x2 Seamless Door",
        "\u200b\u3000↳ Name: hidden enchant table · close spelling",
    ]


def test_grouped_result_titles_follow_the_scope_and_do_not_repeat_the_heading() -> None:
    hit = grouped_build()

    def grouped(scope: SearchScope = SearchScope.RECORDS) -> SearchRequest:
        return SearchRequest("2x2", scope=scope, group_by_build=True)

    records = source_text(_result_description(hit, grouped()), format="plain")
    assert records == "Smallest 2x2 Door (Java Edition) · #42"
    for scope in (SearchScope.BUILDS, SearchScope.ALL):
        description = source_text(_result_description(hit, grouped(scope)), format="plain")
        assert description.splitlines() == [
            "#42 2x2 Seamless Door",
            "Smallest 2x2 Door (Java Edition)",
            "Fastest 2x2 Door (Java Edition)",
        ]
    same = replace(
        hit, catalogue_name=catalogue_name("Smallest 2x2 Door"), evidence=SearchEvidence(), records=hit.records[:1]
    )
    for scope in (SearchScope.BUILDS, SearchScope.ALL):
        assert source_text(_result_description(same, grouped(scope)), format="plain").splitlines() == [
            "#42 Smallest 2x2 Door",
            "Smallest 2x2 Door (Java Edition)",
        ]
        identical = replace(same, catalogue_name=same.records[0].catalogue_name)
        assert source_text(_result_description(identical, grouped(scope)), format="plain").splitlines() == [
            "#42 Smallest 2x2 Door (Java Edition)",
        ]
    assert source_text(_result_description(same, grouped()), format="plain").splitlines() == [
        "Smallest 2x2 Door (Java Edition) · #42",
    ]
    # Only matched words are bold, so highlighting stands out from the row.
    assert source_text(
        _result_description(replace(hit, dimensions=(3, 4, None)), grouped(SearchScope.BUILDS)), format="markdown"
    ).splitlines()[:2] == ["#42 **2x2** Seamless Door", "\u200b\u30003 x 4 x ?"]
    assert "**2x2**" in source_text(_result_description(hit, grouped()), format="markdown")
    assert _result_label(hit, grouped()) == "Smallest 2x2 Door (Java Edition) · #42"
    assert _result_label(replace(hit, source_id="57"), grouped()) == "Smallest 2x2 Door (Java Edition) · #57"


def test_highlights_do_not_interpret_build_titles_as_markdown() -> None:
    highlighted = _highlighted(SearchText("**door**", ((2, 6),)))
    assert source_text(highlighted, format="plain") == "**door**"
    assert source_text(highlighted, format="markdown") == r"\*\***door**\*\*"


async def test_grouped_record_and_holder_navigation_preserves_the_search_page() -> None:
    hit = grouped_build()
    page = SearchPage((hit,), total=11, next=None, prev=PageAnchor(offset=5))
    loaded: list[int] = []

    async def load(build_id: int) -> Build:
        loaded.append(build_id)
        return Door(id=build_id, submission_status=BuildStatus.APPROVED)

    def render(build: Build) -> sl.LayoutNode:
        return sl.paragraph(f"Build card #{build.id}")

    screen = SearchScreen(
        FakeClient.serving(bot_application(search=RecordingSearch())),
        SearchRequest("2x2", offset=10, group_by_build=True),
        page,
        load_build=load,
        render_build=render,
    )
    async with stage(screen) as ui:
        await ui.select("search.open", ["build:42"])
        assert "Build card #42" in ui.texts()
        await ui.press("search-show-records")
        await ui.select("search-records.open", ["result:1"])
        await ui.press("holder-57")
        assert "Build card #57" in ui.texts()
        await ui.press("search-back-records")
        assert any("Smallest **2x2** Door" in text for text in ui.texts())
        await ui.press("search.back")
        assert screen.request.offset == 10
        assert screen.hits == (hit,)
        assert loaded == [42, 57]
        ui.assert_within_limits()


async def test_a_build_card_that_fails_to_load_offers_a_retry_in_its_place() -> None:
    failures = [ConnectionError("database unavailable")]

    async def load(build_id: int) -> Build:
        if failures:
            raise failures.pop()
        return Door(id=build_id, submission_status=BuildStatus.APPROVED)

    def render(build: Build) -> sl.LayoutNode:
        return sl.paragraph(f"Build card #{build.id}")

    hit = grouped_build()
    screen = SearchScreen(
        FakeClient.serving(bot_application(search=RecordingSearch())),
        SearchRequest("2x2", group_by_build=True),
        SearchPage((hit,), total=1, next=None, prev=None),
        load_build=load,
        render_build=render,
    )
    async with stage(screen) as ui:
        await ui.select("search.open", ["build:42"])
        assert "-# Could not load this build." in ui.texts()
        await ui.press("search-build-retry")
        assert "Build card #42" in ui.texts()


async def test_many_grouped_records_and_ties_remain_browsable_within_discord_limits() -> None:
    hit = grouped_build()
    hit = replace(
        hit,
        records=tuple(
            replace(
                hit.records[0],
                source_id=f"result:{index}",
                catalogue_name=catalogue_name(f"Record {index}: " + "2x2 seamless piston door " * 5),
                evidence=SearchEvidence(),
                holder_build_ids=(42, *range(100, 130)),
            )
            for index in range(12)
        ),
    )
    service = RecordingSearch()
    load = AsyncMock(return_value=hit.records)
    with patch.object(service, "build_records", load):
        screen = SearchScreen(
            FakeClient.serving(bot_application(search=service)),
            SearchRequest("door", scope=SearchScope.BUILDS, group_by_build=True, related_record_limit=2),
            SearchPage((replace(hit, records=hit.records[:2], remaining_records=10),), total=1, next=None, prev=None),
        )
        async with stage(screen) as ui:
            assert any("…" in text for text in ui.texts())
            assert all("more records" not in text for text in ui.texts())
            await ui.select("search.open", ["build:42"])
            load.assert_not_awaited()
            await ui.press("search-show-records")
            load.assert_awaited_once()
            await ui.select("search-records.open", ["result:3"])
            assert any("Lowest volume" in text for text in ui.texts())
            assert any("Builds sharing this record" in text for text in ui.texts())
            ui.assert_within_limits()
