"""Complete field names and fixed or indexed values within a search query.

Results include the character range to replace, preserving the rest of the query.
"""

from collections.abc import Sequence
from functools import partial
from typing import Protocol

from squid.core.i18n import localization_for, negotiate_locale
from squid.core.search.application.completion import (
    BOOLEAN_KEYWORDS,
    CompletionContext,
    CompletionKind,
    analyze,
    completes_values,
    render_value,
)
from squid.core.search.domain.fields import FieldDefinition, tag_name_fields
from squid.core.search.domain.scope import SearchScope
from squid.core.suggestions.application import Candidate, rank
from squid.core.suggestions.application.ports import SearchFields
from squid.core.suggestions.application.queries import PersonEntry, SuggestionRepository, TagEntry
from squid.core.suggestions.application.registry import SuggestionSource
from squid.core.suggestions.domain import (
    MAX_QUERY_SUGGESTIONS,
    ReplacementSpan,
    SourceKind,
    Suggestion,
    SuggestionRequest,
    SuggestionResult,
)
from squid.core.suggestions.infrastructure.cache import SuggestionCache
from squid.core.suggestions.infrastructure.providers.search_fields import (
    SearchFieldProvider,
    SearchSortProvider,
    sorted_fields,
    suggestion_registry,
    suggestion_search_scope,
)
from squid.core.tags.domain import TagSemanticKind
from squid_i18n import localization_scope


class FilterValueReader(Protocol):
    """Read indexed values and creator profiles for search completions."""

    async def tag_entries(self, semantic_kind: str | None, *, authority: str | None) -> Sequence[TagEntry]: ...

    async def filter_values(
        self, field_name: str, prefix: str, *, scope: SearchScope = SearchScope.ALL, limit: int
    ) -> Sequence[str]: ...

    async def creator_profiles(self, query: str, *, limit: int) -> Sequence[PersonEntry]: ...


class SearchQueryProvider:
    """Complete the token under the caret in a search query.

    Composed rather than candidate-producing because the caret position changes both what may be
    suggested and what a chosen value replaces, neither of which a flat candidate list can carry.
    """

    def __init__(self, search: SearchFields, filters: FilterValueReader, cache: SuggestionCache) -> None:
        self._search = search
        self._filters = filters
        self._cache = cache

    async def _load_tags(self, scope: SearchScope, locale: str) -> tuple[Candidate, ...]:
        candidates = []
        entries = await self._filters.tag_entries(None, authority=None)
        with localization_scope(localization_for(locale)):
            for kind in TagSemanticKind:
                for entry in entries:
                    if entry.semantic_kind != kind:
                        continue
                    fields = tag_name_fields(kind, entry.authority, scope)
                    if not fields:
                        continue
                    field = fields[-1]
                    candidates.append(
                        Candidate.create(
                            f"{field}:{render_value(entry.display_name, quoted=True)}",
                            label=entry.label,
                            kind=field,
                            terms=entry.terms,
                            priority=-1 if entry.authority == "user" else 0,
                        )
                    )
        return tuple(candidates)

    async def suggest(self, request: SuggestionRequest) -> SuggestionResult:
        scope, locale = suggestion_search_scope(request), negotiate_locale(request.locale)
        registry = suggestion_registry(await self._search.fields(), scope)
        context = analyze(request.query, request.cursor, registry)
        limit = request.limit or MAX_QUERY_SUGGESTIONS
        span = ReplacementSpan(context.start, context.end)

        match context.kind:
            case CompletionKind.RANGE:
                # Range bounds are free-form; this provider does not suggest indexed values for them.
                return SuggestionResult(replacement=span)
            case CompletionKind.FIELD_VALUE:
                return SuggestionResult(items=await self._values(context, limit, scope), replacement=span)
            case CompletionKind.TERM:
                tags = (
                    await self._cache.get(("search-tags", scope, locale), partial(self._load_tags, scope, locale))
                    if context.prefix and scope != SearchScope.METADATA
                    else ()
                )
                return SuggestionResult(items=_terms(context, sorted_fields(registry), limit, tags), replacement=span)

    async def _values(self, context: CompletionContext, limit: int, scope: SearchScope) -> tuple[Suggestion, ...]:
        assert context.field is not None
        if not completes_values(context.field):
            return ()
        profiles: tuple[Suggestion, ...] = ()
        if context.field.name == "creator":
            # A creator profile matches every name its account is credited under, so it comes first.
            profiles = tuple(
                Suggestion(
                    value=render_value(str(person.public_id), quoted=context.quoted),
                    label=person.name,
                    description="all builds by this creator",
                    kind="creator_profile",
                )
                for person in await self._filters.creator_profiles(context.prefix, limit=limit)
            )
            if len(profiles) >= limit:
                return profiles[:limit]
            limit -= len(profiles)
        choices = context.field.choices(scope)
        if choices is not None:
            prefix = context.prefix.strip().casefold()
            values = sorted(value for value in choices if value.casefold().startswith(prefix))[:limit]
        else:
            values = await self._filters.filter_values(context.field.storage, context.prefix, scope=scope, limit=limit)
        # Preserve prefix matching and ordering when quoting the values.
        names = tuple(
            Suggestion(
                value=render_value(value, quoted=context.quoted),
                label=value,
                kind=context.field.name,
            )
            for value in values
        )
        return profiles + names[:limit]


def _terms(
    context: CompletionContext, fields: Sequence[FieldDefinition], limit: int, tags: Sequence[Candidate]
) -> tuple[Suggestion, ...]:
    """Match field names and tags fuzzily, but only complete operators by prefix."""
    candidates: list[Candidate] = [
        # The colon is part of the value: picking a field should leave the caret ready to type a
        # value rather than making the user punctuate it themselves.
        Candidate.create(
            f"{field.name}:",
            label=f"{field.name}:",
            description=field.value_type.value,
            kind="field",
            terms=(field.name, *field.aliases),
        )
        for field in fields
    ]
    if prefix := context.prefix.upper():
        candidates.extend(
            Candidate.create(keyword, description="combine terms", kind="operator")
            for keyword in BOOLEAN_KEYWORDS
            if keyword.startswith(prefix)
        )
    candidates.extend(tags)
    return rank(context.prefix, candidates, limit=limit)


def search_sources(
    search: SearchFields,
    repository: SuggestionRepository,
    cache: SuggestionCache,
) -> tuple[SuggestionSource, ...]:
    return (
        SuggestionSource(
            id="search_query",
            provider=SearchQueryProvider(search, repository, cache),
            kind_label="query",
        ),
        SuggestionSource(
            id="search_fields",
            provider=SearchFieldProvider(search, cache),
            kind=SourceKind.ENUMERABLE,
            kind_label="field",
        ),
        SuggestionSource(
            id="search_sorts",
            provider=SearchSortProvider(search, cache),
            kind=SourceKind.ENUMERABLE,
            kind_label="sort",
        ),
    )
