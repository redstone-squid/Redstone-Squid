"""Typed container views into a replicated document's current transaction."""

import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING

from squid_replication.model import ReplicatedItem, ReplicatedTreeSnapshot, ReplicatedValue, freeze_value

if TYPE_CHECKING:
    from squid_replication.document import ReplicatedDocument


@dataclass(frozen=True, slots=True)
class ReplicatedCounter:
    document: ReplicatedDocument
    path: str

    @property
    def value(self) -> int:
        return self.document.snapshot().counter(self.path)

    def increment(self, amount: int = 1) -> None:
        if isinstance(amount, bool) or not isinstance(amount, int):
            message = "counter increments must be integers"
            raise TypeError(message)
        self.document._participant().stage("increment", self.path, value=amount)


@dataclass(frozen=True, slots=True)
class ReplicatedSet:
    document: ReplicatedDocument
    path: str

    @property
    def value(self) -> frozenset[str]:
        return self.document.snapshot().tagged_set(self.path)

    def add(self, value: str) -> None:
        self.document._participant().stage("add", self.path, value=value)

    def discard(self, value: str) -> None:
        self.document._participant().discard(self.path, value)


@dataclass(frozen=True, slots=True)
class ReplicatedText:
    document: ReplicatedDocument
    path: str

    @property
    def value(self) -> str:
        return self.document.snapshot().text(self.path)

    def insert(self, index: int, value: str) -> None:
        self.document._participant().stage("text_insert", self.path, index=index, value=value)

    def delete(self, index: int, count: int = 1) -> None:
        self.document._participant().stage("text_delete", self.path, index=index, count=count)


@dataclass(frozen=True, slots=True)
class ReplicatedList:
    document: ReplicatedDocument
    path: str

    @property
    def value(self) -> tuple[ReplicatedValue, ...]:
        return self.document.snapshot().sequence(self.path)

    def insert(self, index: int, value: object) -> None:
        self.document._participant().stage("list_insert", self.path, index=index, value=freeze_value(value))

    def delete(self, index: int, count: int = 1) -> None:
        self.document._participant().stage("list_delete", self.path, index=index, count=count)

    def replace(self, index: int, value: object) -> None:
        self.document._participant().stage("list_replace", self.path, index=index, value=freeze_value(value))


@dataclass(frozen=True, slots=True)
class ReplicatedMovableList:
    """A sequence whose items have stable UUIDs across moves and replacements.

    Mutations use the owning document's current transaction; reads return immutable items.
    """

    document: ReplicatedDocument
    path: str

    @property
    def value(self) -> tuple[ReplicatedItem, ...]:
        return self.document.snapshot().movable(self.path)

    def insert(self, index: int, value: object, *, item_id: uuid.UUID | None = None) -> uuid.UUID:
        logical_id = item_id or uuid.uuid7()
        self.document._participant().stage(
            "movable_insert", self.path, index=index, item_id=str(logical_id), value=freeze_value(value)
        )
        return logical_id

    def delete(self, item_id: uuid.UUID) -> None:
        self.document._participant().stage("movable_delete", self.path, item_id=str(item_id))

    def move(self, item_id: uuid.UUID, index: int) -> None:
        self.document._participant().stage("movable_move", self.path, item_id=str(item_id), index=index)

    def replace(self, item_id: uuid.UUID, value: object) -> None:
        self.document._participant().stage(
            "movable_replace", self.path, item_id=str(item_id), value=freeze_value(value)
        )


@dataclass(frozen=True, slots=True)
class ReplicatedMap:
    document: ReplicatedDocument
    path: str

    @property
    def value(self) -> Mapping[str, ReplicatedValue]:
        return self.document.snapshot().mapping(self.path)

    def set(self, key: str, value: object) -> None:
        self.document._participant().stage("map_set", self.path, key=key, value=freeze_value(value))

    def delete(self, key: str) -> None:
        self.document._participant().stage("map_delete", self.path, key=key)


@dataclass(frozen=True, slots=True)
class ReplicatedTree:
    """An ordered forest addressed by stable logical node UUIDs.

    A None parent identifies the root level. Metadata values are deeply frozen before
    staging; mutations require the owning document's transaction.
    """

    document: ReplicatedDocument
    path: str

    @property
    def value(self) -> ReplicatedTreeSnapshot:
        return self.document.snapshot().tree(self.path)

    def create(
        self,
        *,
        parent_id: uuid.UUID | None = None,
        index: int | None = None,
        metadata: Mapping[str, object] | None = None,
        node_id: uuid.UUID | None = None,
    ) -> uuid.UUID:
        logical_id = node_id or uuid.uuid7()
        self.document._participant().stage(
            "tree_create",
            self.path,
            node_id=str(logical_id),
            parent_id=None if parent_id is None else str(parent_id),
            index=index,
            metadata=freeze_value(dict(metadata or {})),
        )
        return logical_id

    def move(self, node_id: uuid.UUID, *, parent_id: uuid.UUID | None = None, index: int | None = None) -> None:
        self.document._participant().stage(
            "tree_move",
            self.path,
            node_id=str(node_id),
            parent_id=None if parent_id is None else str(parent_id),
            index=index,
        )

    def set_metadata(self, node_id: uuid.UUID, key: str, value: object) -> None:
        self.document._participant().stage(
            "tree_metadata", self.path, node_id=str(node_id), key=key, value=freeze_value(value)
        )

    def delete(self, node_id: uuid.UUID) -> None:
        self.document._participant().stage("tree_delete", self.path, node_id=str(node_id))
