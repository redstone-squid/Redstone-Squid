"""Suggestion providers over the public search grammar.

The field registry is already the published contract for what may be queried
(`GET /v1/search/fields`); these turn it into completions so the vocabulary does not have to be
memorized from documentation.
"""

from functools import partial

from squid.core.i18n import localization_for, negotiate_locale
from squid.core.search.application.fields import FieldRegistry
from squid.core.search.domain.fields import FieldDefinition
from squid.core.search.domain.scope import SearchScope
from squid.core.suggestions.application import Candidate
from squid.core.suggestions.application.ports import SearchFields
from squid.core.suggestions.domain import SuggestionRequest
from squid.core.suggestions.infrastructure.cache import SuggestionCache
from squid.core.tags.domain import TagSemanticKind
from squid_i18n import localization_scope

_TAG_DOCUMENT_FIELDS = frozenset({"title", "tag", *TagSemanticKind})
"""The fields indexed for tags, which are what a metadata search finds."""


class SearchFieldProvider:
    """Suggest queryable field names, labelled in the request's language."""

    def __init__(self, search: SearchFields, cache: SuggestionCache) -> None:
        self._search = search
        self._cache = cache

    async def candidates(self, request: SuggestionRequest) -> tuple[Candidate, ...]:
        scope, locale = suggestion_search_scope(request), negotiate_locale(request.locale)
        return await self._cache.get(("search-fields", scope, locale), partial(self._load, scope, locale))

    async def _load(self, scope: SearchScope, locale: str) -> tuple[Candidate, ...]:
        registry = suggestion_registry(await self._search.fields(), scope)
        with localization_scope(localization_for(locale)):
            return tuple(
                Candidate.create(
                    value=field.name,
                    label=(label := field.display_name.resolve()),
                    description=field.name,
                    kind="field",
                    terms=(label, field.name, *field.aliases),
                )
                for field in sorted_fields(registry)
            )


class SearchSortProvider:
    """Suggest the fields a search may be sorted on, in both directions.

    Sort values are emitted in the `field` / `-field` form the API already parses, so picking one
    is a complete answer rather than a fragment the user still has to punctuate.
    """

    def __init__(self, search: SearchFields, cache: SuggestionCache) -> None:
        self._search = search
        self._cache = cache

    async def candidates(self, request: SuggestionRequest) -> tuple[Candidate, ...]:
        scope, locale = suggestion_search_scope(request), negotiate_locale(request.locale)
        return await self._cache.get(("search-sorts", scope, locale), partial(self._load, scope, locale))

    async def _load(self, scope: SearchScope, locale: str) -> tuple[Candidate, ...]:
        registry = suggestion_registry(await self._search.fields(), scope)
        with localization_scope(localization_for(locale)):
            return tuple(
                Candidate.create(value, registry.sort_label(value).resolve(), kind="sort")
                for field in sorted_fields(registry)
                if field.supports_sort
                for value in (field.name, f"-{field.name}")
            )


def suggestion_search_scope(request: SuggestionRequest) -> SearchScope:
    scope = request.context.get("scope", SearchScope.ALL)
    return SearchScope(scope) if scope in SearchScope else SearchScope.ALL


def suggestion_registry(registry: FieldRegistry, scope: SearchScope) -> FieldRegistry:
    """Restrict both field names and value lookups to the selected catalogue."""
    if scope is SearchScope.METADATA:
        return FieldRegistry(field for field in registry.definitions if field.name in _TAG_DOCUMENT_FIELDS)
    return registry.for_scope(scope)


def sorted_fields(registry: FieldRegistry) -> list[FieldDefinition]:
    return sorted(registry.definitions, key=lambda field: field.name)
