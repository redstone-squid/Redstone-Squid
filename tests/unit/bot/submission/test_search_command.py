"""How `/search` turns its typed options into a search request."""

from dataclasses import dataclass
from inspect import unwrap
from types import SimpleNamespace
from typing import Any, cast, override
from unittest.mock import AsyncMock, patch

import pytest

import squid_ui as ui
from squid.bot.catalogue.browse import BuildBrowseScreen
from squid.bot.catalogue.search.entry import SearchTarget
from squid.bot.catalogue.search.results import SearchScreen
from squid.bot.submission.cog import BuildCommands
from squid.core.builds.application import BuildQueryService
from squid.core.builds.domain import BuildStatus
from squid.core.builds.models import Build, Door
from squid.core.pagination import PageAnchor
from squid.core.records.application import PublicRecordQueryService
from squid.core.records.application.metrics import MetricUnit, RecordMetric
from squid.core.records.domain import RecordCriterion
from squid.core.search.application import SearchService
from squid.core.search.application.fields import DEFAULT_FIELD_REGISTRY, FieldRegistry
from squid.core.search.application.results import BuildSearchHit, RecordSearchHit, SearchPage
from squid.core.search.domain import (
    FieldMatch,
    SearchEvidence,
    SearchRequest,
    SearchScope,
)
from squid.runtime import BotApplication
from squid_ui.ext.discord.testing import stage
from tests.support.catalogue import catalogue_name
from tests.support.discord import FakeClient, serve
from tests.support.services import bot_application
from tests.support.settings import RuntimeSettingsStub
from tests.unit.bot.catalogue.test_build_browse_state import _screen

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
    notification_site_url: str | None = None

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


def grouped_build() -> BuildSearchHit:
    return BuildSearchHit(
        "42",
        catalogue_name("2x2 Seamless Door"),
        "confirmed",
        evidence=SearchEvidence(
            (
                FieldMatch("title", "2x2 Seamless Door", ((0, 3),), query_term="2x2"),
                FieldMatch("title", "2x2无缝门", ((0, 3),), query_term="2x2", locale="zh-CN"),
                FieldMatch("creator", "Luminos", ((0, 7),), close=True, query_term="Lumnos", method="fuzzy"),
                FieldMatch("title", "2x2无缝门", ((3, 5),), query_term="无缝", locale="zh-CN"),
            )
        ),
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


async def test_grouped_record_and_holder_navigation_preserves_the_search_page() -> None:
    hit = grouped_build()
    page = SearchPage((hit,), total=11, next=None, prev=PageAnchor(offset=5))
    loaded: list[int] = []

    async def load(build_id: int) -> Build:
        loaded.append(build_id)
        return Door(id=build_id, submission_status=BuildStatus.APPROVED)

    def render(build: Build) -> ui.LayoutNode:
        return ui.paragraph(f"Build card #{build.id}")

    screen = SearchScreen(
        FakeClient.serving(bot_application(search=RecordingSearch())),
        SearchRequest("2x2 Lumnos 无缝", scope=SearchScope.BUILDS, offset=10, group_by_build=True),
        page,
        load_build=load,
        render_build=render,
    )
    async with stage(screen) as staged:
        assert staged.has_text("Lumnos → __Luminos__")
        assert staged.has_text("2x2__无缝__门")
        await staged.select(["2x2 Seamless Door · #42"])
        assert "Build card #42" in staged.texts()
        await staged.press("Records")
        await staged.select(["Smallest 2x2 Door (Java Edition)"])
        assert staged.has_text("Volume 48 blocks")
        await staged.press("Open build #57")
        assert "Build card #57" in staged.texts()
        await staged.press("Records")
        assert staged.has_text("Smallest __2x2__ Door")
        await staged.press([control for control in staged.controls() if control.name == "Back"][-1])
        assert screen.request.offset == 10
        assert screen.hits == (hit,)
        assert loaded == [42, 57]
        staged.assert_within_limits()
