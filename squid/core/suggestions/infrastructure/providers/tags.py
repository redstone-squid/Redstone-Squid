"""Suggestion providers over the tag definitions.

These serve the same approved definitions the submission form's option sources publish, so a
restriction picked in Discord, on the web form, and in-game is spelled identically.
"""

from collections.abc import Sequence
from functools import partial
from typing import Protocol

from squid.core.builds.domain.compatibility import BuildEditions
from squid.core.builds.domain.models import BuildKind
from squid.core.i18n import localization_for, negotiate_locale
from squid.core.permissions.domain.catalogue import TAG_PROPOSAL_LIST
from squid.core.suggestions.application import Candidate
from squid.core.suggestions.application.queries import TagEntry
from squid.core.suggestions.application.registry import SuggestionSource
from squid.core.suggestions.domain import SourceKind, SuggestionRequest, ValueType, Visibility
from squid.core.suggestions.infrastructure.cache import SuggestionCache
from squid.core.tags.domain import TagSemanticKind
from squid.core.tags.models import TagDefinition
from squid_i18n import localization_scope


class TagReader(Protocol):
    """Read approved tag values shaped for matching."""

    async def tag_entries(
        self,
        semantic_kind: str,
        *,
        build_kind: str | None = None,
        authority: str | None = "official",
    ) -> Sequence[TagEntry]: ...


class PendingTagDefinitions(Protocol):
    """Read the tag definitions awaiting moderation."""

    async def pending(self) -> Sequence[TagDefinition]: ...


class TagProvider:
    """Suggest approved tag names, submitting stable keys or numeric IDs."""

    def __init__(
        self,
        reader: TagReader,
        semantic_kind: str,
        cache: SuggestionCache,
        *,
        build_kind: str | None = None,
        authority: str | None = "official",
        by_id: bool = False,
    ) -> None:
        self._reader = reader
        self._semantic_kind = semantic_kind
        self._build_kind = build_kind
        self._authority = authority
        self._by_id = by_id
        self._cache = cache

    async def candidates(self, request: SuggestionRequest) -> tuple[Candidate, ...]:
        locale = negotiate_locale(request.locale)
        key = ("tags", self._semantic_kind, self._build_kind, self._authority, self._by_id, locale)
        candidates = await self._cache.get(key, partial(self._load, locale))
        editions = BuildEditions.of_release(request.context.get("edition"))
        return (
            tuple(item for item in candidates if editions.allows(item.suggestion.edition)) if editions else candidates
        )

    async def _load(self, locale: str) -> tuple[Candidate, ...]:
        entries = _ordered(
            await self._reader.tag_entries(self._semantic_kind, build_kind=self._build_kind, authority=self._authority)
        )
        with localization_scope(localization_for(locale)):
            return tuple(
                Candidate.create(
                    value=str(entry.id) if self._by_id else entry.stable_key,
                    label=entry.label,
                    description=entry.description or _alias_hint(entry),
                    build_count=entry.build_count,
                    kind=entry.semantic_kind,
                    terms=entry.terms + ((str(entry.id),) if self._by_id else ()),
                    value_type=entry.value_type,
                    edition=entry.edition,
                    restriction_type=entry.restriction_type,
                    applies_to=entry.applies_to,
                )
                for entry in entries
            )


class PendingTagProvider:
    """Suggest tag proposals awaiting a moderation decision, keyed by their numeric id."""

    def __init__(self, tags: PendingTagDefinitions) -> None:
        self._tags = tags

    async def candidates(self, request: SuggestionRequest) -> tuple[Candidate, ...]:
        del request
        # Deliberately uncached: a moderator works down this list and must not be offered a
        # proposal they approved a second ago.
        return tuple(
            Candidate.create(
                value=str(item.id),
                label=item.display_name,
                description=f"#{item.id} · {item.semantic_kind.value}",
                kind="tag",
                terms=(item.display_name, item.stable_key, str(item.id)),
            )
            for item in await self._tags.pending()
        )


def _ordered(entries: Sequence[TagEntry]) -> list[TagEntry]:
    """Sort in Python rather than trusting the database collation.

    The order decides the content revision an enumerable source publishes, and a revision that
    moves because a server's collation differs would look to clients like the option set changed.
    """
    return sorted(entries, key=lambda entry: (entry.display_name.casefold(), entry.stable_key))


def _alias_hint(entry: TagEntry) -> str | None:
    """Show why an alias matched, so a hit on a name that is not the label is not confusing."""
    if not entry.aliases:
        return None
    return "also " + ", ".join(entry.aliases[:3])


def form_tag_sources(repository: TagReader, cache: SuggestionCache) -> tuple[SuggestionSource, ...]:
    return (
        SuggestionSource(
            id="approved_restrictions",
            provider=TagProvider(repository, TagSemanticKind.RESTRICTION.value, cache, authority=None),
            kind=SourceKind.ENUMERABLE,
            multi_value=",",
            kind_label="restriction",
        ),
        SuggestionSource(
            id="approved_patterns",
            provider=TagProvider(repository, TagSemanticKind.PATTERN.value, cache),
            kind=SourceKind.ENUMERABLE,
            multi_value=",",
            kind_label="pattern",
        ),
        SuggestionSource(
            id="approved_showcase_tags",
            provider=TagProvider(repository, TagSemanticKind.SHOWCASE.value, cache, authority=None),
            kind=SourceKind.ENUMERABLE,
            multi_value=",",
            kind_label="showcase",
        ),
    )


def tag_sources(
    repository: TagReader, tags: PendingTagDefinitions, cache: SuggestionCache
) -> tuple[SuggestionSource, ...]:
    return (
        SuggestionSource(
            id="tags_pending",
            provider=PendingTagProvider(tags),
            visibility=Visibility.REQUIRES_NODE,
            required_nodes=(TAG_PROPOSAL_LIST.name,),
            value_type=ValueType.INTEGER,
            kind_label="tag",
        ),
        SuggestionSource(
            id="showcase_tag_ids",
            provider=TagProvider(repository, TagSemanticKind.SHOWCASE.value, cache, authority=None, by_id=True),
            kind=SourceKind.ENUMERABLE,
            value_type=ValueType.INTEGER,
            kind_label="showcase",
        ),
        SuggestionSource(
            id="restriction_ids",
            provider=TagProvider(repository, TagSemanticKind.RESTRICTION.value, cache, by_id=True),
            kind=SourceKind.ENUMERABLE,
            value_type=ValueType.INTEGER,
            multi_value=",",
            kind_label="restriction",
        ),
        SuggestionSource(
            id="door_types",
            # Door types are patterns declared applicable to doors, not a separate kind.
            provider=TagProvider(repository, TagSemanticKind.PATTERN.value, cache, build_kind=BuildKind.DOOR),
            kind=SourceKind.ENUMERABLE,
            kind_label="pattern",
        ),
    )
