"""Suggestion-shaped reads, each using an independent database scope."""

from collections.abc import Collection, Sequence
from dataclasses import dataclass
from typing import Protocol
from uuid import UUID

from squid.core.creators.domain.names import CreditedNameCount
from squid.core.creators.domain.profiles import PublicHandle
from squid.core.search.domain.scope import SearchScope
from squid.core.tags.official import OFFICIAL_TAGS
from squid.core.unit_of_work import ReadUnitOfWork, UnitOfWorkFactory
from squid.core.versions.domain import Edition


@dataclass(frozen=True, slots=True)
class TagEntry:
    """One tag value and every string that should match it."""

    id: int
    stable_key: str
    display_name: str
    semantic_kind: str
    aliases: tuple[str, ...] = ()
    value_type: str | None = None
    description: str | None = None
    build_count: int | None = None
    restriction_type: str | None = None
    applies_to: tuple[str, ...] = ()
    authority: str = "official"
    edition: Edition | None = None

    @property
    def label(self) -> str:
        """The name in the reader's language."""
        return OFFICIAL_TAGS.label(self.display_name) if self.authority == "official" else self.display_name

    @property
    def terms(self) -> tuple[str, ...]:
        """Everything a reader may type to find the tag, in English or their own language."""
        return tuple(dict.fromkeys((self.label, self.display_name, self.stable_key, *self.aliases)))


@dataclass(frozen=True, slots=True)
class DocumentEntry:
    """One projected resource offered as a completion."""

    source_key: str
    title: str
    subtitle: str | None
    status: str | None


@dataclass(frozen=True, slots=True)
class AccountEntry:
    """An account staff can pick: its usual name, and the name or ID that matched the query."""

    public_id: UUID
    name: str
    matched: str


@dataclass(frozen=True, slots=True)
class PersonEntry:
    """A public creator, with enough to tell apart two who share a name."""

    public_id: UUID
    name: str
    """The name that matched the query, or their usual one."""
    handles: tuple[PublicHandle, ...]
    build_count: int
    claimed: bool


class SuggestionRepository(Protocol):
    """Read candidate data inside the caller's transaction.

    Status and authority filters come from the registered provider. Implementations
    do not authorize the requester; the service checks visibility before calling.
    """

    async def tag_entries(
        self, semantic_kind: str | None, *, build_kind: str | None = None, authority: str | None = "official"
    ) -> Sequence[TagEntry]: ...
    async def documents(
        self, resource_kind: str, query: str, *, statuses: Collection[str] | None = None, limit: int
    ) -> Sequence[DocumentEntry]: ...
    async def conversion_versions(self) -> Sequence[tuple[int, str]]: ...

    async def version_ids(self) -> Sequence[tuple[int, str]]: ...
    async def accounts(self, query: str, *, limit: int) -> Sequence[AccountEntry]: ...
    async def creator_profiles(self, query: str, *, limit: int) -> Sequence[PersonEntry]: ...
    async def filter_values(
        self, field_name: str, prefix: str, *, scope: SearchScope = SearchScope.ALL, limit: int
    ) -> Sequence[str]: ...
    async def record_titles(self, query: str, *, limit: int) -> Sequence[tuple[str, str]]: ...
    async def creators(self, query: str, *, limit: int) -> Sequence[str]: ...
    async def unattributed_names(self, query: str, *, limit: int) -> Sequence[CreditedNameCount]: ...


class SuggestionQueryService:
    """Give each provider read its own unit of work so concurrent calls do not share a session."""

    def __init__(self, *, uow_factory: UnitOfWorkFactory[SuggestionUnitOfWork]) -> None:
        self._uow_factory = uow_factory

    async def tag_entries(
        self, semantic_kind: str | None, *, build_kind: str | None = None, authority: str | None = "official"
    ) -> Sequence[TagEntry]:
        async with self._uow_factory() as uow:
            return await uow.suggestions.tag_entries(semantic_kind, build_kind=build_kind, authority=authority)

    async def documents(
        self, resource_kind: str, query: str, *, statuses: Collection[str] | None = None, limit: int
    ) -> Sequence[DocumentEntry]:
        async with self._uow_factory() as uow:
            return await uow.suggestions.documents(resource_kind, query, statuses=statuses, limit=limit)

    async def conversion_versions(self) -> Sequence[tuple[int, str]]:
        async with self._uow_factory() as uow:
            return await uow.suggestions.conversion_versions()

    async def version_ids(self) -> Sequence[tuple[int, str]]:
        async with self._uow_factory() as uow:
            return await uow.suggestions.version_ids()

    async def accounts(self, query: str, *, limit: int) -> Sequence[AccountEntry]:
        async with self._uow_factory() as uow:
            return await uow.suggestions.accounts(query, limit=limit)

    async def creator_profiles(self, query: str, *, limit: int) -> Sequence[PersonEntry]:
        async with self._uow_factory() as uow:
            return await uow.suggestions.creator_profiles(query, limit=limit)

    async def filter_values(
        self, field_name: str, prefix: str, *, scope: SearchScope = SearchScope.ALL, limit: int
    ) -> Sequence[str]:
        async with self._uow_factory() as uow:
            return await uow.suggestions.filter_values(field_name, prefix, scope=scope, limit=limit)

    async def record_titles(self, query: str, *, limit: int) -> Sequence[tuple[str, str]]:
        async with self._uow_factory() as uow:
            return await uow.suggestions.record_titles(query, limit=limit)

    async def creators(self, query: str, *, limit: int) -> Sequence[str]:
        async with self._uow_factory() as uow:
            return await uow.suggestions.creators(query, limit=limit)

    async def unattributed_names(self, query: str, *, limit: int) -> Sequence[CreditedNameCount]:
        async with self._uow_factory() as uow:
            return await uow.suggestions.unattributed_names(query, limit=limit)


class SuggestionUnitOfWork(ReadUnitOfWork, Protocol):
    @property
    def suggestions(self) -> SuggestionRepository: ...
