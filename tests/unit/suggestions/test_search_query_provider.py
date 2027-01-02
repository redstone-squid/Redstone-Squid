"""Query-language completion tests that need no database."""

from collections.abc import Iterator, Sequence
from uuid import UUID

import pytest

from squid.core.actors import ActingContext, AnonymousActor, current_acting_context
from squid.core.cache import TtlCache
from squid.core.search.application.fields import DEFAULT_FIELD_REGISTRY, FieldRegistry
from squid.core.search.domain.scope import SearchScope
from squid.core.suggestions.application.queries import PersonEntry, TagEntry
from squid.core.suggestions.domain import SuggestionRequest
from squid.core.suggestions.infrastructure.providers.search_query import SearchQueryProvider


@pytest.fixture(autouse=True)
def public_query() -> Iterator[None]:
    with current_acting_context.set(ActingContext.direct(AnonymousActor())):
        yield


class StaticFields:
    def __init__(self, registry: FieldRegistry = DEFAULT_FIELD_REGISTRY) -> None:
        self.registry = registry

    async def fields(self) -> FieldRegistry:
        return self.registry


class FakeFilterValues:
    def __init__(self, values: dict[str, list[str]] | None = None) -> None:
        self.values = values or {}
        self.calls: list[tuple[str, str, int]] = []

    async def tag_entries(
        self, semantic_kind: str | None, *, build_kind: str | None = None, authority: str | None = "official"
    ) -> Sequence[TagEntry]:
        assert semantic_kind is None
        assert authority is None
        return [
            TagEntry(1, "a", "Alpha", "pattern", aliases=("woven",), authority="user"),
            TagEntry(2, "z", "Zig Zag", "pattern", aliases=("woven",)),
        ]

    async def creator_profiles(self, query: str, *, limit: int) -> Sequence[PersonEntry]:
        profiles = [PersonEntry(UUID("9d10eb8e-3bd0-44d6-a207-a6a4dc564e58"), "Bob", (), 1, claimed=True)]
        return [profile for profile in profiles if profile.name.casefold().startswith(query.casefold())][:limit]

    async def filter_values(
        self, field_name: str, prefix: str, *, scope: SearchScope = SearchScope.ALL, limit: int
    ) -> Sequence[str]:
        self.calls.append((field_name, prefix, limit))
        return [value for value in self.values.get(field_name, []) if value.casefold().startswith(prefix.casefold())]


def provider(values: dict[str, list[str]] | None = None) -> tuple[SearchQueryProvider, FakeFilterValues]:
    filters = FakeFilterValues(values)
    return SearchQueryProvider(StaticFields(), filters, cache=TtlCache()), filters


async def suggest(query: str, cursor: int | None = None, **values: list[str]):
    instance, filters = provider(values)
    result = await instance.suggest(SuggestionRequest(source="search_query", query=query, cursor=cursor, limit=10))
    return result, filters


async def test_freeform_alias_prefers_official_patterns_and_replaces_one_term() -> None:
    result, _ = await suggest("width:3 wove")
    assert [item.value for item in result.items[:2]] == ['pattern:"Zig Zag"', 'tag:"Alpha"']
    assert result.replacement is not None
    assert (result.replacement.start, result.replacement.end) == (8, 12)


async def test_tag_completions_use_the_fields_indexed_in_each_catalogue() -> None:
    instance, _ = provider()
    for scope, expected in (
        ("records", ['type:"Zig Zag"']),
        ("builds", ['pattern:"Zig Zag"', 'tag:"Alpha"']),
    ):
        result = await instance.suggest(
            SuggestionRequest(source="search_query", query="wove", context={"scope": scope})
        )
        assert [item.value for item in result.items if item.kind != "field"] == expected


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("criterion:", ["fastest", "fastest_smallest", "first", "frontier", "smallest", "smallest_fastest"]),
        ("criterion:FAST", ["fastest", "fastest_smallest"]),
        ('criterion:"small', ['"smallest"', '"smallest_fastest"']),
        ("criterion:unknown", []),
    ],
)
async def test_record_criteria_are_suggested_without_indexed_records(query: str, expected: list[str]) -> None:
    result, filters = await suggest(query)

    assert [item.value for item in result.items] == expected
    assert filters.calls == []
    assert result.replacement is not None
    assert (result.replacement.start, result.replacement.end) == (len("criterion:"), len(query))


async def test_the_replacement_span_covers_only_the_value() -> None:
    result, _ = await suggest("kind:door restriction:sea", restriction=["Seamless"])
    assert result.replacement is not None
    assert (result.replacement.start, result.replacement.end) == (22, 25)


async def test_a_value_with_a_space_is_quoted_but_labelled_plainly() -> None:
    result, _ = await suggest("restriction:full", restriction=["Full Lamp"])
    assert [item.value for item in result.items] == ['"Full Lamp"']
    assert [item.label for item in result.items] == ["Full Lamp"]


async def test_an_explicit_cursor_completes_mid_query() -> None:
    result, filters = await suggest("restriction:sea AND width:3", cursor=15, restriction=["Seamless"])
    assert filters.calls == [("restriction", "sea", 10)]
    assert result.replacement is not None
    assert (result.replacement.start, result.replacement.end) == (12, 15)
