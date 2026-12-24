"""Typed container views into a replicated document's current transaction."""

import uuid
from collections.abc import Mapping
from dataclasses import dataclass

import squid_replication.document as document_model
from squid_replication.model import ReplicatedItem, ReplicatedTreeSnapshot, ReplicatedValue, freeze_uuid, freeze_value


@dataclass(frozen=True, slots=True)
class _Container:
    document: document_model.ReplicatedDocument
    path: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "path", str.__str__(self.path))

    def _stage(self, kind: str, **data: object) -> None:
        # Negative offsets would invoke Python slicing in lists, but native
        # unsigned offsets in text and movable lists.
        for name in ("index", "count"):
            if name not in data:
                continue
            value = data[name]
            if value is None and name == "index" and kind in {"tree_create", "tree_move"}:
                continue
            if not isinstance(value, int) or isinstance(value, bool) or (offset := int.__int__(value)) < 0:
                message = f"{name} must be a nonnegative integer"
                raise ValueError(message)
            data[name] = offset
        self.document._edit(lambda branch: branch.stage(kind, self.path, **data))


@dataclass(frozen=True, slots=True)
class ReplicatedCounter(_Container):
    @property
    def value(self) -> int:
        return self.document.snapshot().counter(self.path)

    def increment(self, amount: int = 1) -> None:
        if isinstance(amount, bool) or not isinstance(amount, int):
            message = "counter increments must be integers"
            raise TypeError(message)
        self._stage("increment", value=int.__int__(amount))


@dataclass(frozen=True, slots=True)
class ReplicatedSet(_Container):
    @property
    def value(self) -> frozenset[str]:
        return self.document.snapshot().tagged_set(self.path)

    def add(self, value: str) -> None:
        self._stage("add", value=str.__str__(value))

    def discard(self, value: str) -> None:
        self._stage("discard", value=str.__str__(value))


@dataclass(frozen=True, slots=True)
class ReplicatedText(_Container):
    @property
    def value(self) -> str:
        return self.document.snapshot().text(self.path)

    def insert(self, index: int, value: str) -> None:
        self._stage("text_insert", index=index, value=str.__str__(value))

    def delete(self, index: int, count: int = 1) -> None:
        self._stage("text_delete", index=index, count=count)


@dataclass(frozen=True, slots=True)
class ReplicatedList(_Container):
    @property
    def value(self) -> tuple[ReplicatedValue, ...]:
        return self.document.snapshot().sequence(self.path)

    def insert(self, index: int, value: object) -> None:
        self._stage("list_insert", index=index, value=freeze_value(value))

    def delete(self, index: int, count: int = 1) -> None:
        self._stage("list_delete", index=index, count=count)

    def replace(self, index: int, value: object) -> None:
        self._stage("list_replace", index=index, value=freeze_value(value))


@dataclass(frozen=True, slots=True)
class ReplicatedMovableList(_Container):
    """A sequence whose items have stable UUIDs across moves and replacements.

    Mutations use the owning document's current transaction; reads return immutable items.
    """

    @property
    def value(self) -> tuple[ReplicatedItem, ...]:
        return self.document.snapshot().movable(self.path)

    def insert(self, index: int, value: object, *, item_id: uuid.UUID | None = None) -> uuid.UUID:
        logical_id = uuid.uuid7() if item_id is None else freeze_uuid(item_id)
        self._stage("movable_insert", index=index, item_id=str(logical_id), value=freeze_value(value))
        return logical_id

    def delete(self, item_id: uuid.UUID) -> None:
        self._stage("movable_delete", item_id=str(freeze_uuid(item_id)))

    def move(self, item_id: uuid.UUID, index: int) -> None:
        self._stage("movable_move", item_id=str(freeze_uuid(item_id)), index=index)

    def replace(self, item_id: uuid.UUID, value: object) -> None:
        self._stage("movable_replace", item_id=str(freeze_uuid(item_id)), value=freeze_value(value))


@dataclass(frozen=True, slots=True)
class ReplicatedMap(_Container):
    @property
    def value(self) -> Mapping[str, ReplicatedValue]:
        return self.document.snapshot().mapping(self.path)

    def set(self, key: str, value: object) -> None:
        self._stage("map_set", key=str.__str__(key), value=freeze_value(value))

    def delete(self, key: str) -> None:
        self._stage("map_delete", key=str.__str__(key))


@dataclass(frozen=True, slots=True)
class ReplicatedTree(_Container):
    """An ordered forest addressed by stable logical node UUIDs.

    A None parent identifies the root level. Metadata values are deeply frozen before
    staging; mutations require the owning document's transaction.
    """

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
        logical_id = uuid.uuid7() if node_id is None else freeze_uuid(node_id)
        self._stage(
            "tree_create",
            node_id=str(logical_id),
            parent_id=None if parent_id is None else str(freeze_uuid(parent_id)),
            index=index,
            metadata=freeze_value(metadata if metadata is not None else {}),
        )
        return logical_id

    def move(self, node_id: uuid.UUID, *, parent_id: uuid.UUID | None = None, index: int | None = None) -> None:
        self._stage(
            "tree_move",
            node_id=str(freeze_uuid(node_id)),
            parent_id=None if parent_id is None else str(freeze_uuid(parent_id)),
            index=index,
        )

    def set_metadata(self, node_id: uuid.UUID, key: str, value: object) -> None:
        self._stage("tree_metadata", node_id=str(freeze_uuid(node_id)), key=str.__str__(key), value=freeze_value(value))

    def delete(self, node_id: uuid.UUID) -> None:
        self._stage("tree_delete", node_id=str(freeze_uuid(node_id)))
