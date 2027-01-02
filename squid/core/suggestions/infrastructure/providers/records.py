"""Suggestion providers over computed record categories and credited creators."""

from collections.abc import Sequence
from typing import Protocol

from squid.core.creators.domain.names import CreditedNameCount
from squid.core.i18n import localization_for, negotiate_locale, tr
from squid.core.permissions.domain.catalogue import ACCOUNT_PROFILE_MODERATE, PERM_SUBJECT_INSPECT
from squid.core.suggestions.application import Candidate
from squid.core.suggestions.application.queries import PersonEntry, SuggestionRepository
from squid.core.suggestions.application.registry import SuggestionSource
from squid.core.suggestions.domain import (
    MAX_QUERY_SUGGESTIONS,
    Suggestion,
    SuggestionRequest,
    SuggestionResult,
    Visibility,
)
from squid_i18n import localization_scope


class CreatorReader(Protocol):
    """Read credited creator names."""

    async def creators(self, query: str, *, limit: int) -> Sequence[str]: ...


class AccountProvider:
    """Offer account IDs to profile moderators and permission inspectors."""

    def __init__(self, repository: SuggestionRepository) -> None:
        self._repository = repository

    async def suggest(self, request: SuggestionRequest) -> SuggestionResult:
        rows = await self._repository.accounts(request.query, limit=request.limit or MAX_QUERY_SUGGESTIONS)
        return SuggestionResult(
            items=tuple(
                Suggestion(
                    value=str(entry.public_id),
                    label=entry.name,
                    # The ID tells apart accounts that share a name.
                    description=str(entry.public_id) if entry.matched == entry.name else entry.matched,
                    kind="account",
                )
                for entry in rows
            )
        )


class RecordTitleReader(Protocol):
    """Read record title identifiers."""

    async def record_titles(self, query: str, *, limit: int) -> Sequence[tuple[str, str]]: ...


def _known_as(person: PersonEntry) -> str | None:
    """Where else to find somebody and how much they built, which tells apart people who share a name."""
    places = [handle.value for handle in person.handles if handle.value != person.name][:2]
    return " · ".join([*places, *([_builds(person.build_count)] if person.build_count else [])]) or None


def _builds(count: int) -> str:
    return tr(
        t"""
        suggestions-person-builds = {{ $count ->
            [one] {count} build
           *[other] {count} builds
        }}
        """
    ).resolve()


class PeopleProvider:
    """Suggest creators by name, address or platform ID, ranked by the database, submitting their public ID.

    With `names`, also suggest credited names that belong to nobody yet, which submit as written.
    """

    def __init__(self, reader: SuggestionRepository, *, names: bool = False) -> None:
        self._reader = reader
        self._names = names

    async def suggest(self, request: SuggestionRequest) -> SuggestionResult:
        limit = request.limit or MAX_QUERY_SUGGESTIONS
        people = await self._reader.creator_profiles(request.query, limit=limit)
        names: Sequence[CreditedNameCount] = ()
        if self._names and request.query.strip() and len(people) < limit:
            names = await self._reader.unattributed_names(request.query, limit=limit - len(people))
        with localization_scope(localization_for(negotiate_locale(request.locale))):
            return SuggestionResult(
                items=(
                    *(
                        Suggestion(
                            value=str(person.public_id),
                            label=person.name,
                            description=_known_as(person),
                            kind="creator",
                        )
                        for person in people
                    ),
                    *(
                        Suggestion(
                            value=name.name,
                            label=name.name,
                            description=_builds(name.build_count),
                            kind="credited_name",
                        )
                        for name in names
                    ),
                )
            )


class RecordTitleProvider:
    """Suggest records by title or record ID."""

    def __init__(self, reader: RecordTitleReader) -> None:
        self._reader = reader

    async def candidates(self, request: SuggestionRequest) -> tuple[Candidate, ...]:
        record_titles = await self._reader.record_titles(request.query, limit=request.limit or MAX_QUERY_SUGGESTIONS)
        return tuple(
            Candidate.create(
                record_id,
                label=title,
                kind="record_title",
                terms=(title, record_id),
            )
            for record_id, title in record_titles
        )


class CreatorProvider:
    """Suggest creator names already credited on a build."""

    def __init__(self, reader: CreatorReader) -> None:
        self._reader = reader

    async def candidates(self, request: SuggestionRequest) -> tuple[Candidate, ...]:
        creators = await self._reader.creators(request.query, limit=request.limit or MAX_QUERY_SUGGESTIONS)
        return tuple(Candidate.create(name, kind="creator") for name in creators)


def record_sources(repository: SuggestionRepository) -> tuple[SuggestionSource, ...]:
    return (
        SuggestionSource(
            id="accounts",
            provider=AccountProvider(repository),
            visibility=Visibility.REQUIRES_NODE,
            required_nodes=(ACCOUNT_PROFILE_MODERATE.name, PERM_SUBJECT_INSPECT.name),
            kind_label="account",
        ),
        SuggestionSource(
            id="creators",
            provider=CreatorProvider(repository),
            kind_label="creator",
            multi_value=",",
        ),
        SuggestionSource(
            id="creator_profiles",
            provider=PeopleProvider(repository),
            kind_label="creator",
        ),
        SuggestionSource(
            id="people",
            provider=PeopleProvider(repository, names=True),
            kind_label="creator",
        ),
        SuggestionSource(
            id="record_titles",
            provider=RecordTitleProvider(repository),
            kind_label="record_title",
        ),
    )
