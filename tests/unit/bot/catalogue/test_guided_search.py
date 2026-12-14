"""Query text and builder controls edit the same expression."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import anyio
import pytest

from squid.bot.catalogue.search.clauses import CatalogueQuery
from squid.bot.catalogue.search.filters import CatalogueSearch, GuidedSearch
from squid.core.actors import AnonymousActor, UserActor
from squid.core.search.application.parser import SearchQueryParser
from squid.core.search.domain.scope import SearchScope
from squid.core.suggestions.application import Candidate, SuggestionRegistry, SuggestionService
from squid.core.suggestions.application import SuggestionSource as RegisteredSource
from squid.core.suggestions.domain import SourceKind
from squid_ui.ext.discord.testing import StagedUI, iter_component_payloads, stage
from tests.support.discord import serve
from tests.unit.suggestions.test_services import RecordingProvider

pytestmark = pytest.mark.usefixtures("discord_screen_context")


def editor(query: str = "") -> GuidedSearch:
    parser = SearchQueryParser(scope=SearchScope.BUILDS)
    search = CatalogueSearch()
    search.query = CatalogueQuery.from_text(parser, query)
    return GuidedSearch(search, parser=parser, on_apply=AsyncMock(side_effect=search.apply))


async def test_edit_boolean_group_preserves_other_clauses() -> None:
    screen = editor("(width:3 OR width:4) AND height:5")
    async with stage(screen) as ui:
        form = await ui.press("edit-0", expect="form")
        await form.submit({"value": "6", "operator": "0"})
        assert screen.search.query.text == "(width:6 OR width:4) AND height:5"
        form = await ui.press("advanced", expect="form")
        await form.submit({"query": ""})
        assert screen.search.query.text == ""
        assert screen.clauses == ()


def _suggestions(*sources: tuple[str, tuple[Candidate, ...]]) -> SuggestionService:
    return SuggestionService(
        SuggestionRegistry.of(
            RegisteredSource(
                name,
                RecordingProvider(items),
                kind=SourceKind.ENUMERABLE if name in {"search_fields", "search_sorts"} else SourceKind.QUERIED,
            )
            for name, items in sources
        ),
        actor=AnonymousActor(),
    )


def _install(ui: StagedUI[GuidedSearch], monkeypatch: pytest.MonkeyPatch, service: SuggestionService) -> None:
    monkeypatch.setattr(
        ui._client,
        "actors",
        SimpleNamespace(resolve=AsyncMock(return_value=UserActor(discord_user_id=1))),
        raising=False,
    )
    serve(ui._client, SimpleNamespace(suggestions=service))


async def _choose(ui: StagedUI[GuidedSearch], picker: str, *values: str) -> None:
    with anyio.fail_after(2):
        while not ui.is_visible(f"{picker}.results"):
            await anyio.sleep(0.01)
    await ui.select(f"{picker}.results", values)


async def test_cancelling_a_filter_batch_discards_entered_values(monkeypatch: pytest.MonkeyPatch) -> None:
    service = _suggestions(
        ("search_fields", (Candidate.create("width", "Width"), Candidate.create("height", "Height"))),
    )
    screen = editor("width:3 OR width:4")
    async with stage(screen) as ui:
        _install(ui, monkeypatch, service)
        await ui.press("field")
        await _choose(ui, "filter-lookup", "width", "height")
        form = await ui.press("value", expect="form")
        await form.submit({"value": "5", "operator": "2"})
        assert ui.control("change-field").payload["label"] == "Cancel adding filters"
        await ui.press("change-field")

        assert screen.search.query.text == "width:3 OR width:4"
        await _choose(ui, "filter-lookup", "height")
        form = await ui.press("value", expect="form")
        await form.submit({"value": "7", "operator": "0"})
        assert screen.search.query.text == "(width:3 OR width:4) AND height:7"


async def test_filter_edit_and_remove_share_one_action_row() -> None:
    screen = editor("width:3")
    async with stage(screen) as ui:
        edit = ui.control("edit-0")
        remove = ui.control("remove-0")
        rows = [item for item in iter_component_payloads(ui._view().to_components()) if item.get("type") == 1]
        assert any(
            {edit.custom_id, remove.custom_id} <= {child.get("custom_id") for child in row.get("components", [])}
            for row in rows
        )
        assert edit.payload["label"] == "Width is 3"


async def test_choose_multiple_tags_then_require_both(monkeypatch: pytest.MonkeyPatch) -> None:
    service = _suggestions(
        ("search_fields", (Candidate.create("tag", "Tag"),)),
        ("approved_showcase_tags", (Candidate.create("slim", "Slim"), Candidate.create("seamless", "Seamless"))),
    )
    screen = editor("width<=5")
    async with stage(screen) as ui:
        _install(ui, monkeypatch, service)
        await ui.press("field")
        await _choose(ui, "filter-lookup", "tag")
        await _choose(ui, "value-lookup", "slim", "seamless")
        assert screen.search.query.text == 'width<=5 AND (tag:"slim" OR tag:"seamless")'
        await ui.press("switch-1")
        assert screen.search.query.text == 'width<=5 AND tag:"slim" AND tag:"seamless"'
        ui.assert_within_limits()
