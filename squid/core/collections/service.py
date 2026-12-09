"""Ordered collections of public catalogue items."""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Annotated, Literal, Protocol
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field
from whenever import Instant

from squid.core.actors import Actor
from squid.core.collections.models import Collection, CollectionEntry, CollectionVisibility
from squid.core.errors import ConflictError, ErrorCode, NotFoundError, StaleRevisionError, ValidationError
from squid.core.unit_of_work import UnitOfWork, UnitOfWorkFactory


class CatalogueTarget(BaseModel):
    kind: Literal["build", "record", "tag"]
    id: Annotated[int, Field(gt=0, le=2**63 - 1)]


class CreatorTarget(BaseModel):
    kind: Literal["creator"]
    id: UUID


type CollectionTarget = Annotated[CatalogueTarget | CreatorTarget, Field(discriminator="kind")]


class CollectionSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: Annotated[str, Field(min_length=1, max_length=160)]
    visibility: CollectionVisibility = CollectionVisibility.PRIVATE


class AddEntry(BaseModel):
    target: CollectionTarget
    note: Annotated[str | None, Field(max_length=4000)] = None


class CollectionCreate(CollectionSettings):
    first_entry: AddEntry | None = None


@dataclass(frozen=True)
class MoveEntry:
    entry_id: UUID
    before_entry_id: UUID | None


@dataclass(frozen=True)
class EditNote:
    entry_id: UUID
    note: str | None


@dataclass(frozen=True)
class RemoveEntry:
    entry_id: UUID


@dataclass(frozen=True)
class CollectionSummary:
    id: UUID
    title: str
    visibility: CollectionVisibility
    revision: int


@dataclass(frozen=True)
class CollectionItem:
    id: UUID
    note: str | None
    target: CollectionTarget | None
    title: str | None
    holder_build_ids: tuple[int, ...] = ()


@dataclass(frozen=True)
class CollectionDetail(CollectionSummary):
    entries: tuple[CollectionItem, ...]


def collection_title(settings: CollectionSettings) -> str:
    title = settings.title.strip()
    if not title:
        msg = "A collection title must contain text."
        raise ValidationError(msg)
    return title


class CollectionRepository(Protocol):
    async def lock_owner_and_count(self, owner: int) -> int: ...
    def add(self, collection: Collection) -> None: ...
    async def delete(self, row: Collection) -> None: ...
    async def remove_entry(self, collection: Collection, entry: CollectionEntry) -> None: ...
    async def list_owned(self, owner: int, offset: int, limit: int) -> tuple[CollectionSummary, ...]: ...
    async def list_public(self, owner: UUID, offset: int, limit: int) -> tuple[CollectionSummary, ...]: ...
    async def get(self, collection_id: UUID, *, editing: bool) -> Collection | None: ...
    async def entries(self, collection_id: UUID) -> list[CollectionEntry]: ...
    async def resolve(self, entries: Sequence[CollectionEntry]) -> tuple[CollectionItem, ...]: ...
    async def append(
        self, collection_id: UUID, position: int, target: CollectionTarget, note: str | None
    ) -> CollectionEntry: ...


class CollectionUnitOfWork(UnitOfWork, Protocol):
    @property
    def collections(self) -> CollectionRepository: ...


class CollectionService:
    def __init__(self, uow_factory: UnitOfWorkFactory[CollectionUnitOfWork], *, actor: Actor):
        self._actor = actor
        self._uow_factory = uow_factory

    async def create(self, settings: CollectionCreate) -> CollectionSummary:
        async with self._uow_factory() as uow:
            owner = self._actor.require_account_id()
            if await uow.collections.lock_owner_and_count(owner) >= 200:
                raise ConflictError(code=ErrorCode.COLLECTION_LIMIT)
            row = Collection(
                owner_account_id=owner,
                title=collection_title(settings),
                visibility=settings.visibility,
            )
            uow.collections.add(row)
            if settings.first_entry is not None:
                first = settings.first_entry
                await uow.collections.append(row.id, 0, first.target, first.note)
            await uow.commit()
            return CollectionSummary(row.id, row.title, row.visibility, row.revision)

    async def list_owned(self, offset: int, limit: int) -> tuple[CollectionSummary, ...]:
        async with self._uow_factory() as uow:
            return await uow.collections.list_owned(self._actor.require_account_id(), offset, limit)

    async def list_public(self, owner: UUID, offset: int, limit: int) -> tuple[CollectionSummary, ...]:
        async with self._uow_factory() as uow:
            return await uow.collections.list_public(owner, offset, limit)

    async def get(self, collection_id: UUID, *, include_private: bool) -> CollectionDetail:
        async with self._uow_factory() as uow:
            row = await uow.collections.get(collection_id, editing=False)
            if row is None or (
                row.visibility == CollectionVisibility.PRIVATE
                and (not include_private or row.owner_account_id != self._actor.linked_account_id)
            ):
                raise NotFoundError
            entries = await uow.collections.entries(collection_id)
            return CollectionDetail(
                row.id, row.title, row.visibility, row.revision, await uow.collections.resolve(entries)
            )

    @staticmethod
    async def _owned(repo: CollectionRepository, collection_id: UUID, owner: int, expected: int | None) -> Collection:
        row = await repo.get(collection_id, editing=True)
        if row is None or row.owner_account_id != owner:
            raise NotFoundError
        if expected is not None and expected != row.revision:
            raise StaleRevisionError(expected, row.revision)
        return row

    async def delete(self, collection_id: UUID, expected: int | None) -> None:
        async with self._uow_factory() as uow:
            await uow.collections.delete(
                await self._owned(uow.collections, collection_id, self._actor.require_account_id(), expected)
            )
            await uow.commit()

    async def edit(
        self,
        collection_id: UUID,
        expected: int | None,
        change: CollectionSettings | AddEntry | MoveEntry | RemoveEntry | EditNote,
    ) -> CollectionDetail:
        async with self._uow_factory() as uow:
            row = await self._owned(uow.collections, collection_id, self._actor.require_account_id(), expected)
            entries = await uow.collections.entries(collection_id)
            by_id = {entry.id: entry for entry in entries}
            match change:
                case CollectionSettings():
                    row.title = collection_title(change)
                    row.visibility = change.visibility
                case AddEntry():
                    if len(entries) >= 500:
                        raise ConflictError(code=ErrorCode.COLLECTION_ENTRY_LIMIT)
                    position = entries[-1].position + 1 if entries else 0
                    entry = await uow.collections.append(collection_id, position, change.target, change.note)
                    entries.append(entry)
                case _:
                    entry = by_id.get(change.entry_id)
                    if entry is None:
                        raise NotFoundError
                    match change:
                        case RemoveEntry():
                            entries.remove(entry)
                            await uow.collections.remove_entry(row, entry)
                        case EditNote():
                            entry.note = change.note
                        case MoveEntry() if change.before_entry_id != entry.id:
                            entries.remove(entry)
                            if change.before_entry_id is None:
                                entries.append(entry)
                            elif change.before_entry_id in by_id:
                                entries.insert(entries.index(by_id[change.before_entry_id]), entry)
                            else:
                                raise NotFoundError
                            for position, item in enumerate(entries):
                                item.position = position
            if not isinstance(change, RemoveEntry):
                row.revision += 1
                row.updated_at = Instant.now()
            result = CollectionDetail(
                row.id, row.title, row.visibility, row.revision, await uow.collections.resolve(entries)
            )
            await uow.commit()
            return result
