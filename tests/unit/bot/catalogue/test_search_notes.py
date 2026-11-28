"""Catalogue result notes explain matches that distinguish individual rows."""

from dataclasses import replace

import pytest

from squid.bot.catalogue.search.clauses import CatalogueQuery
from squid.bot.catalogue.search.results import SearchScreen
from squid.core.search.application.parser import SearchQueryParser
from squid.core.search.application.results import SearchPage
from squid.core.search.domain import FieldMatch, SearchEvidence, SearchRequest, SearchScope
from squid_ui.ext.discord.testing import stage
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
    screen = SearchScreen(RecordingSearch(), request, SearchPage((record,), 1, None, None))
    async with stage(screen, owner=object()) as ui:
        notes = [line for text in ui.texts() for line in text.splitlines() if "↳" in line]
        assert notes == ([f"\u200b\u3000↳ {expected}"] if expected else [])
