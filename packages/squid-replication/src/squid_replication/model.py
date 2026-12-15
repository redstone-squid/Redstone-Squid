"""Backend-neutral immutable values exposed by replicated documents."""

import math
import uuid
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Never, override

type ReplicatedPrimitive = bool | int | float | str | None
type ReplicatedValue = ReplicatedPrimitive | tuple[ReplicatedValue, ...] | Mapping[str, ReplicatedValue]

_MAX_JSON_DEPTH = 16
_MIN_INT64 = -(2**63)
_MAX_INT64 = 2**63 - 1


def freeze_uuid(value: object) -> uuid.UUID:
    """Keep the UUID bits independent of subclass formatting, equality and hashing."""
    if type(value) is uuid.UUID and type(value.int) is int:
        return value
    if not isinstance(value, uuid.UUID):
        message = "replicated item and node identities must be UUIDs"
        raise TypeError(message)
    return uuid.UUID(int=int.__int__(value.int), is_safe=value.is_safe)


def freeze_value(value: object, *, depth: int = 0) -> ReplicatedValue:
    """Validate a JSON-like value and copy it into deeply immutable containers.

    Lists and tuples become tuples; string-keyed mappings become read-only mappings.
    Integers must fit signed 64 bits, floats must be finite, and nesting is limited to
    16 levels. Unsupported types or mapping keys raise TypeError; numeric and depth
    limits raise ValueError.
    """
    if depth > _MAX_JSON_DEPTH:
        message = f"replicated values cannot exceed {_MAX_JSON_DEPTH} nested levels"
        raise ValueError(message)
    if value is None or isinstance(value, bool):
        return value
    # Match the primitive returned by the backend, even for an enum or a
    # scalar subclass with its own formatting or equality.
    if isinstance(value, str):
        return str.__str__(value)
    if isinstance(value, int):
        value = int.__int__(value)
        if not _MIN_INT64 <= value <= _MAX_INT64:
            message = "replicated value integers must fit a signed 64-bit value"
            raise ValueError(message)
        return value
    if isinstance(value, float):
        value = float.__float__(value)
        if not math.isfinite(value):
            message = "replicated value floats must be finite"
            raise ValueError(message)
        return value
    if isinstance(value, list | tuple):
        return tuple(freeze_value(item, depth=depth + 1) for item in value)
    if isinstance(value, Mapping):
        return _freeze_entries(value, depth=depth + 1)
    message = f"unsupported replicated value {type(value).__name__}"
    raise TypeError(message)


def thaw_value(value: ReplicatedValue) -> object:
    """Convert one frozen public value to the mutable shape accepted by Loro."""
    if isinstance(value, tuple):
        return [thaw_value(item) for item in value]
    if isinstance(value, Mapping):
        return {key: thaw_value(item) for key, item in value.items()}
    return value


# Both operations visit only frozen values. Every mapping is a read-only proxy.
def _same_value(left: object, right: object) -> bool:
    # Python equates True, 1 and 1.0, but each produces a different JSON value.
    if left is right:
        return True
    if isinstance(left, MappingProxyType) and isinstance(right, MappingProxyType):
        return len(left) == len(right) and all(
            key in right and _same_value(item, right[key]) for key, item in left.items()
        )
    if isinstance(left, tuple) and isinstance(right, tuple):
        return len(left) == len(right) and all(_same_value(a, b) for a, b in zip(left, right, strict=True))
    if type(left) is not type(right) or left != right:
        return False
    # Loro preserves the sign of zero, which can change displayed text.
    if isinstance(left, float) and isinstance(right, float) and left == 0.0:
        return math.copysign(1, left) == math.copysign(1, right)
    return True


def _value_hash(value: object) -> int:
    # A mapping's iteration order is not part of snapshot equality.
    if isinstance(value, MappingProxyType):
        return hash(frozenset((key, _value_hash(item)) for key, item in value.items()))
    if isinstance(value, tuple):
        return hash(tuple(_value_hash(item) for item in value))
    if isinstance(value, float) and value == 0.0:
        return hash((float, value, math.copysign(1, value)))
    if isinstance(value, int | float):
        return hash((type(value), value))
    return hash(value)


@dataclass(frozen=True, slots=True, eq=False)
class ReplicatedItem:
    """One stable logical item in a movable replicated list."""

    item_id: uuid.UUID
    value: ReplicatedValue

    def __init__(self, item_id: uuid.UUID, value: object) -> None:
        object.__setattr__(self, "item_id", freeze_uuid(item_id))
        object.__setattr__(self, "value", freeze_value(value))

    @override
    def __eq__(self, other: object) -> bool:
        if not isinstance(other, ReplicatedItem):
            return NotImplemented
        return self.item_id == other.item_id and _same_value(self.value, other.value)

    @override
    def __hash__(self) -> int:
        return hash((self.item_id, _value_hash(self.value)))


@dataclass(frozen=True, slots=True, eq=False)
class ReplicatedTreeNode:
    """One immutable logical node in a replicated tree snapshot."""

    node_id: uuid.UUID
    parent_id: uuid.UUID | None
    children: tuple[uuid.UUID, ...]
    metadata: Mapping[str, ReplicatedValue]

    def __init__(
        self,
        node_id: uuid.UUID,
        parent_id: uuid.UUID | None,
        children: Iterable[uuid.UUID],
        metadata: Mapping[str, object],
    ) -> None:
        object.__setattr__(self, "node_id", freeze_uuid(node_id))
        object.__setattr__(self, "parent_id", None if parent_id is None else freeze_uuid(parent_id))
        object.__setattr__(self, "children", tuple(map(freeze_uuid, children)))
        object.__setattr__(self, "metadata", _freeze_entries(metadata))

    @override
    def __eq__(self, other: object) -> bool:
        if not isinstance(other, ReplicatedTreeNode):
            return NotImplemented
        return (
            self.node_id == other.node_id
            and self.parent_id == other.parent_id
            and self.children == other.children
            and _same_value(self.metadata, other.metadata)
        )

    @override
    def __hash__(self) -> int:
        return hash((self.node_id, self.parent_id, self.children, _value_hash(self.metadata)))


@dataclass(frozen=True, slots=True)
class ReplicatedTreeSnapshot:
    """An immutable forest indexed by stable logical node identity."""

    roots: tuple[uuid.UUID, ...]
    nodes: Mapping[uuid.UUID, ReplicatedTreeNode]

    def __init__(self, roots: Iterable[uuid.UUID], nodes: Mapping[uuid.UUID, ReplicatedTreeNode]) -> None:
        indexed: dict[uuid.UUID, ReplicatedTreeNode] = {}
        for key, node in nodes.items():
            node_id = freeze_uuid(key)
            if node_id in indexed:
                message = f"duplicate replicated node {node_id}"
                raise ValueError(message)
            indexed[node_id] = node
        object.__setattr__(self, "roots", tuple(map(freeze_uuid, roots)))
        object.__setattr__(self, "nodes", MappingProxyType(indexed))

    @override
    def __hash__(self) -> int:
        return hash((self.roots, _value_hash(self.nodes)))

    def node(self, node_id: uuid.UUID) -> ReplicatedTreeNode | None:
        return self.nodes.get(freeze_uuid(node_id))


_EMPTY: Mapping[str, Never] = MappingProxyType({})
_EMPTY_TREE = ReplicatedTreeSnapshot((), {})
_EMPTY_SET: frozenset[str] = frozenset()


def _index[T](items: Iterable[tuple[str, T]], *, ordered: bool = True) -> Mapping[str, T]:
    # String subclasses can override ordering, equality and hashing. Convert
    # before sorting or inserting so every replica sees the same keys.
    result: dict[str, T] = {}
    for key, value in items:
        if not isinstance(key, str):
            message = "replicated object keys must be strings"
            raise TypeError(message)
        key = str.__str__(key)
        if key in result:
            message = f"duplicate replicated key {key!r}"
            raise ValueError(message)
        result[key] = value
    if not result:
        return _EMPTY
    if ordered and len(result) > 1:
        result = dict(sorted(result.items()))
    return MappingProxyType(result)


def _freeze_entries(entries: Mapping[str, object], *, depth: int = 0) -> Mapping[str, ReplicatedValue]:
    # Index map and tree entries deterministically, retaining nested object order.
    return _index(((key, freeze_value(item, depth=depth)) for key, item in entries.items()), ordered=depth == 0)


@dataclass(frozen=True, slots=True, eq=False)
class ReplicatedSnapshot:
    """Immutable containers indexed by path, in deterministic path order.

    Accessors return zero or the corresponding empty value for an absent path.
    """

    counters: Mapping[str, int]
    sets: Mapping[str, frozenset[str]]
    texts: Mapping[str, str]
    lists: Mapping[str, tuple[ReplicatedValue, ...]]
    movable_lists: Mapping[str, tuple[ReplicatedItem, ...]]
    maps: Mapping[str, Mapping[str, ReplicatedValue]]
    trees: Mapping[str, ReplicatedTreeSnapshot]
    _hash: int | None = field(init=False, repr=False, compare=False, metadata={"stable_identity": False})

    def __init__(
        self,
        counters: Mapping[str, int] = _EMPTY,
        sets: Mapping[str, Iterable[str]] = _EMPTY,
        texts: Mapping[str, str] = _EMPTY,
        lists: Mapping[str, Iterable[object]] = _EMPTY,
        movable_lists: Mapping[str, Iterable[ReplicatedItem]] = _EMPTY,
        maps: Mapping[str, Mapping[str, object]] = _EMPTY,
        trees: Mapping[str, ReplicatedTreeSnapshot] = _EMPTY,
    ) -> None:
        counts = ((path, value if isinstance(value, bool) else int.__int__(value)) for path, value in counters.items())
        tags = ((path, frozenset(map(str.__str__, items))) for path, items in sets.items())
        sequences = ((path, tuple(freeze_value(item) for item in items)) for path, items in lists.items())
        registers = ((path, _freeze_entries(items)) for path, items in maps.items())
        object.__setattr__(self, "counters", _index(counts))
        object.__setattr__(self, "sets", _index(tags))
        object.__setattr__(self, "texts", _index((path, str.__str__(value)) for path, value in texts.items()))
        object.__setattr__(self, "lists", _index(sequences))
        object.__setattr__(self, "movable_lists", _index((path, tuple(items)) for path, items in movable_lists.items()))
        object.__setattr__(self, "maps", _index(registers))
        object.__setattr__(self, "trees", _index(trees.items()))
        object.__setattr__(self, "_hash", None)

    @override
    def __eq__(self, other: object) -> bool:
        if not isinstance(other, ReplicatedSnapshot):
            return NotImplemented
        if self is other:
            return True
        if self._hash is not None and other._hash is not None and self._hash != other._hash:
            return False
        return (
            _same_value(self.counters, other.counters)
            and self.sets == other.sets
            and self.texts == other.texts
            and _same_value(self.lists, other.lists)
            and self.movable_lists == other.movable_lists
            and _same_value(self.maps, other.maps)
            and self.trees == other.trees
        )

    @override
    def __hash__(self) -> int:
        cached = self._hash
        if cached is None:
            cached = _value_hash(
                (self.counters, self.sets, self.texts, self.lists, self.movable_lists, self.maps, self.trees)
            )
            object.__setattr__(self, "_hash", cached)
        return cached

    def counter(self, path: str) -> int:
        return self.counters.get(str.__str__(path), 0)

    def tagged_set(self, path: str) -> frozenset[str]:
        return self.sets.get(str.__str__(path), _EMPTY_SET)

    def text(self, path: str) -> str:
        return self.texts.get(str.__str__(path), "")

    def sequence(self, path: str) -> tuple[ReplicatedValue, ...]:
        return self.lists.get(str.__str__(path), ())

    def movable(self, path: str) -> tuple[ReplicatedItem, ...]:
        return self.movable_lists.get(str.__str__(path), ())

    def mapping(self, path: str) -> Mapping[str, ReplicatedValue]:
        return self.maps.get(str.__str__(path), _EMPTY)

    def tree(self, path: str) -> ReplicatedTreeSnapshot:
        return self.trees.get(str.__str__(path), _EMPTY_TREE)


__all__ = [
    "ReplicatedItem",
    "ReplicatedPrimitive",
    "ReplicatedSnapshot",
    "ReplicatedTreeNode",
    "ReplicatedTreeSnapshot",
    "ReplicatedValue",
]
