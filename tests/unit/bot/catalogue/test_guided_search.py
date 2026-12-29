"""Query text and builder controls edit the same expression."""

from types import SimpleNamespace
from typing import override
from unittest.mock import AsyncMock

import anyio
import pytest

import squid_ui as ui
from squid.bot.app import RedstoneSquid
from squid.bot.catalogue.search.clauses import CatalogueQuery
from squid.bot.catalogue.search.filters import CatalogueSearch, GuidedSearch
from squid.bot.routes import AppNode, AppRequest
from squid.core.actors import AnonymousActor, UserActor
from squid.core.search.application.parser import SearchQueryParser
from squid.core.search.domain.scope import SearchScope
from squid.core.suggestions.application import Candidate, SuggestionRegistry, SuggestionService
from squid.core.suggestions.application import SuggestionSource as RegisteredSource
from squid.core.suggestions.domain import SourceKind
from squid_ui.ext.discord import PressEvent
from squid_ui.ext.discord.target_types import ComponentsV2Target
from squid_ui.ext.discord.testing import StagedUI, iter_component_payloads, stage
from tests.support.discord import serve
from tests.unit.suggestions.test_services import RecordingProvider

pytestmark = pytest.mark.usefixtures("discord_screen_context")


def editor(query: str = "") -> GuidedSearch:
    parser = SearchQueryParser(scope=SearchScope.BUILDS)
    search = CatalogueSearch(CatalogueQuery.from_text(parser, query))
    return GuidedSearch(search, parser=parser, on_apply=AsyncMock(side_effect=search.apply))


class _Host(ui.Component[ComponentsV2Target, AppRequest]):
    """Starts the editor from a press, as the catalogue's Edit search does."""

    def __init__(self, editor: GuidedSearch) -> None:
        self.editor = editor

    @override
    def render(self) -> tuple[AppNode, ...]:
        return (ui.actions(ui.action("Start", self._start, key="start"), key="host", overflow="menu"), self.editor)

    async def _start(self, event: PressEvent[RedstoneSquid]) -> None:
        await self.editor.start(event)


async def test_edit_boolean_group_preserves_other_clauses() -> None:
    screen = editor("(width:3 OR width:4) AND height:5")
    async with stage(screen) as ui:
        form = await ui.press(selector='Button[label="Width is 3"]', expect="form")
        await form.submit({"value": "6"})
        assert screen.search.query.text == "(width:6 OR width:4) AND height:5"
        form = await ui.press("Type a query", expect="form")
        await form.submit({"query": ""})
        assert screen.search.query.text == ""
        assert not screen.search.filters


def serve_suggestions(
    staged: StagedUI, monkeypatch: pytest.MonkeyPatch, *sources: tuple[str, tuple[Candidate, ...]]
) -> None:
    """Answer the staged client's suggestion lookups from fixed candidates."""
    service = SuggestionService(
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
    monkeypatch.setattr(
        staged._client,
        "actors",
        SimpleNamespace(resolve=AsyncMock(return_value=UserActor(discord_user_id=1))),
        raising=False,
    )
    serve(staged._client, SimpleNamespace(suggestions=service))


async def _loaded(ui: StagedUI, *options: str) -> tuple[str, ...]:
    """Wait for a menu to offer these options."""
    with anyio.fail_after(2):
        while not any(set(options) <= set(control.options.values()) for control in ui.controls()):
            await anyio.sleep(0.01)
    return options


async def test_one_typed_field_opens_its_form_and_cancelling_a_batch_discards_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    screen = editor("width:3 OR width:4")
    async with stage(_Host(screen)) as ui:
        fields = (Candidate.create("width", "Width"), Candidate.create("height", "Height"))
        serve_suggestions(ui, monkeypatch, ("search_fields", fields))
        await ui.press("Start")
        options = await _loaded(ui, "Width", "Height")
        assert ui.has_text("• Height")
        await ui.select(options)
        form = await ui.press("Set Width filter", expect="form")
        await form.submit({"value": "3..5"})
        await ui.press("Cancel adding filters")

        assert screen.search.query.text == "width:3 OR width:4"
        form = await ui.select(await _loaded(ui, "Height"), expect="form")
        await form.submit({"value": "<=7"})
        assert screen.search.query.text == "(width:3 OR width:4) AND height<=7"
        assert ui.is_visible("Choose fields to filter by")


async def test_filter_edit_and_remove_share_one_action_row() -> None:
    screen = editor("width:3")
    async with stage(screen) as ui:
        rows = [item for item in iter_component_payloads(ui._view().to_components()) if item.get("type") == 1]
        assert any(
            {"Width is 3", "Remove"} <= {child.get("label") for child in row.get("components", [])} for row in rows
        )


async def test_choose_multiple_tags_then_require_both(monkeypatch: pytest.MonkeyPatch) -> None:
    screen = editor("width<=5")
    async with stage(_Host(screen)) as ui:
        serve_suggestions(
            ui,
            monkeypatch,
            ("search_fields", (Candidate.create("tag", "Tag"),)),
            ("approved_showcase_tags", (Candidate.create("slim", "Slim"), Candidate.create("seamless", "Seamless"))),
        )
        await ui.press("Start")
        await ui.select(await _loaded(ui, "Tag"))
        await ui.select(await _loaded(ui, "Slim", "Seamless"))
        assert screen.search.query.text == 'width<=5 AND (tag:"slim" OR tag:"seamless")'
        await ui.press(selector='Button[label="Match all of these values"]')
        assert screen.search.query.text == 'width<=5 AND tag:"slim" AND tag:"seamless"'
        ui.assert_within_limits()
