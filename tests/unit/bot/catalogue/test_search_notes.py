"""Catalogue result notes explain matches that distinguish individual rows."""

from dataclasses import replace

import pytest

from squid.bot.catalogue.search.clauses import CatalogueQuery
from squid.bot.catalogue.search.results import SearchScreen
from squid.core.search.application.parser import SearchQueryParser
from squid.core.search.application.results import SearchPage
from squid.core.search.domain import FieldMatch, SearchEvidence, SearchRequest, SearchScope
from squid_ui.ext.discord.testing import stage
from tests.support.discord import FakeClient
from tests.support.services import bot_application
from tests.unit.bot.submission.test_search_command import RecordingSearch, grouped_build

pytestmark = pytest.mark.usefixtures("discord_screen_context")


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("", None),
        ('restriction:"No Clocks"', None),
        ("version_scope:all_time OR version_scope:up_to_date", "Version scope: **All time**"),
    ],
)
async def test_record_notes_respect_the_effective_query(query: str, expected: str | None) -> None:
    parser = SearchQueryParser(scope=SearchScope.RECORDS)
    effective = CatalogueQuery.from_text(parser, query).effective_query(parser)
    matches = [FieldMatch("version_scope", "all_time", ((0, 8),))]
    if "restriction" in query:
        matches.append(FieldMatch("restriction", "No Clocks", ((0, 9),)))
    record = replace(grouped_build().records[0], evidence=SearchEvidence(tuple(matches)))
    request = SearchRequest(query, scope=SearchScope.RECORDS, parsed_query=effective)
    screen = SearchScreen(
        FakeClient.serving(bot_application(search=RecordingSearch())), request, SearchPage((record,), 1, None, None)
    )
    async with stage(screen) as ui:
        notes = [line for text in ui.texts() for line in text.splitlines() if "↳" in line]
        assert notes == ([f"\u200b\u3000↳ {expected}"] if expected else [])


async def test_empty_record_page_explains_index_lag() -> None:
    page = SearchPage((), 0, None, None, records_indexing=True)
    screen = SearchScreen(FakeClient.serving(bot_application(search=RecordingSearch())), SearchRequest("glass"), page)
    async with stage(screen) as ui:
        message = "\n".join(ui.texts())
        assert "Records are still being indexed." in message
        assert "No results match" not in message


async def test_capped_record_page_omits_record_counts() -> None:
    record = grouped_build().records[0]
    page = SearchPage((record,), 1, None, None, total_is_bounded=True)
    screen = SearchScreen(FakeClient.serving(bot_application(search=RecordingSearch())), SearchRequest("door"), page)
    async with stage(screen) as ui:
        message = "\n".join(ui.texts())
        assert "results" not in message
        assert "Door (Java Edition)" in message
