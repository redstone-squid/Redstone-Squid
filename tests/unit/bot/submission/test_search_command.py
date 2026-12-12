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
from squid.bot.catalogue.search.results import SearchScreen, _highlighted, _result_description
from squid.bot.submission import cog as submission_cog
from squid.bot.submission.cog import BuildCommands, SearchModeChoice
from squid.core.builds.application import BuildQueryService
from squid.core.builds.application.queries import PublicBuildCreator
from squid.core.builds.domain import BuildStatus
from squid.core.builds.models import Build, Door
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


async def test_explicit_build_scope_overrides_the_record_title_filter() -> None:
    search = RecordingSearch()

    screen = await _run(_cog(search), query="smallest 5x5", scope=SearchTarget.builds)

    assert isinstance(screen, BuildBrowseScreen)
    assert screen._mode == "builds"
    assert search.requests[0].scope is SearchScope.BUILDS


async def test_the_users_text_is_parenthesised_so_or_cannot_escape() -> None:
    """`kind:pattern a OR b` would parse as `(kind:pattern AND a) OR b`."""
    search = RecordingSearch()

    await _run(_cog(search), query="a OR b", scope=SearchTarget.patterns)

    assert search.requests[0].query == "kind:pattern (a OR b)"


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


def grouped_build() -> BuildSearchHit:
    return BuildSearchHit(
        "42",
        catalogue_name("2x2 Seamless Door"),
        "confirmed",
        evidence=SearchEvidence((FieldMatch("title", "2x2 Seamless Door", ((0, 3),)),)),
        records=(
            RecordSearchHit(
                "record:1",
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
                "record:2",
                catalogue_name("Fastest 2x2 Door", "Java Edition"),
                42,
                "2x2 Seamless Door",
                RecordCriterion.FASTEST,
                holder_build_ids=(42,),
                metrics={"opening_time": RecordMetric.render(4, MetricUnit.GAME_TICKS)},
            ),
        ),
    )


def test_record_result_names_tied_holders() -> None:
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
        "\u200b\u300048 blocks",
        "#42 Seamless Door",
        "#57 Flush Door",
    ]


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
        await ui.select("search-records.open", ["record:1"])
        await ui.press("holder-57")
        assert "Build card #57" in ui.texts()
        await ui.press("search-back-records")
        assert ui.has_text("Smallest **2x2** Door")
        await ui.press("search.back")
        assert screen.request.offset == 10
        assert screen.hits == (hit,)
        assert loaded == [42, 57]
        ui.assert_within_limits()
