"""Implement document replication and selective undo with Loro.

LoroEngine keeps native containers private and exposes immutable Squid snapshots.
Each local action records semantic operations, such as replacing a particular list
item, alongside Loro's causal versions. Undo uses those operations to check whether
the action still owns the values it would restore; a later write produces a conflict.
Authority maps record that ownership as the most recent operation ID for each item.

LoroTextEngine is a separate, standalone adapter used for backend comparison tests.
"""

import base64
import binascii
import json
import re
import secrets
import uuid
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from importlib.metadata import version as distribution_version
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, TypeGuard, cast

from pydantic import BaseModel, ConfigDict, Field, JsonValue, ValidationError, field_validator

from squid_reactivity.transactions import ConflictDetail

if TYPE_CHECKING:
    # `loro` is an optional backend imported lazily inside the engines, so its types are
    # only available to the checker.
    from loro import Frontiers, LoroDoc, LoroValue, TreeID
from squid_replication.document import (
    ReplicationBackendIntegrityError,
    ReplicationCorruptUpdateError,
    ReplicationResyncRequiredError,
)
from squid_replication.model import (
    ReplicatedItem,
    ReplicatedSnapshot,
    ReplicatedTreeNode,
    ReplicatedTreeSnapshot,
    freeze_value,
    thaw_value,
)
from squid_replication.transport import MAX_CHECKPOINT_BYTES, MAX_UPDATE_BYTES

_MAX_OPERATIONS = 10_000
_MAX_PATH_BYTES = 512
_MAX_ROOTS = 256
_MAX_CONTAINER_ITEMS = 100_000
_MAX_SNAPSHOT_BYTES = 8_388_608
_UUID = re.compile(r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}")
_ROOT_PREFIX = "$squid$"
_OPERATION_FIELDS = {
    "increment": frozenset({"value"}),
    "add": frozenset({"value"}),
    "remove": frozenset({"value", "tags"}),
    "restore": frozenset({"value", "tags", "undoes"}),
    "text_insert": frozenset({"index", "value"}),
    "text_delete": frozenset({"index", "count"}),
    "text_diff": frozenset(),
    "list_insert": frozenset({"index", "value", "item_id"}),
    "list_delete": frozenset({"items"}),
    "list_delete_ids": frozenset({"items"}),
    "list_restore": frozenset({"items", "item_ids"}),
    "list_replace": frozenset({"item_id", "previous_value"}),
    "list_replace_by_id": frozenset({"item_id", "previous_value"}),
    "movable_insert": frozenset({"item_id", "value"}),
    "movable_delete": frozenset({"item_ids", "items"}),
    "movable_delete_ids": frozenset({"item_ids", "items"}),
    "movable_restore": frozenset({"item_ids", "items"}),
    "movable_move": frozenset({"item_id", "previous_before_id", "previous_after_id"}),
    "movable_move_between": frozenset({"item_id", "previous_before_id", "previous_after_id"}),
    "movable_replace": frozenset({"item_id", "previous_value"}),
    "movable_replace_by_id": frozenset({"item_id", "previous_value"}),
    "map_set": frozenset({"key", "previous_present", "previous_value"}),
    "map_delete": frozenset({"key", "previous_present", "previous_value"}),
    "map_restore": frozenset({"key", "previous_present", "previous_value"}),
    "tree_create": frozenset({"node_id"}),
    "tree_move": frozenset({"node_id", "previous_parent_id", "previous_index"}),
    "tree_move_between": frozenset({"node_id", "previous_parent_id", "previous_index"}),
    "tree_metadata": frozenset({"node_id", "key", "previous_present", "previous_value"}),
    "tree_metadata_restore": frozenset({"node_id", "key", "previous_present", "previous_value"}),
    "tree_delete": frozenset({"node_id", "subtree"}),
    "tree_restore": frozenset({"node_id"}),
}


@dataclass(frozen=True, slots=True)
class LoroTextOperation:
    kind: str
    index: int
    value: str | int


@dataclass(frozen=True, slots=True)
class LoroPrepared:
    base: bytes | None
    update: bytes
    before: bytes
    after: bytes


@dataclass(frozen=True, slots=True)
class LoroChangeToken:
    before: bytes
    after: bytes

    def encode(self) -> bytes:
        before_size = len(self.before).to_bytes(4, "big")
        return before_size + self.before + self.after

    @classmethod
    def decode(cls, data: bytes) -> LoroChangeToken:
        size = int.from_bytes(data[:4], "big")
        return cls(data[4 : 4 + size], data[4 + size :])


class LoroTextBranch:
    def __init__(self, engine: LoroTextEngine) -> None:
        self._engine = engine
        self.doc = engine.doc.fork()
        self.doc.peer_id = engine.doc.peer_id
        self._base_vv = engine.doc.oplog_vv
        self._before = engine.doc.oplog_frontiers.encode()

    def apply(self, operation: LoroTextOperation) -> None:
        text = self.doc.get_text("text")
        if operation.kind == "insert":
            assert isinstance(operation.value, str)
            text.insert(operation.index, operation.value)
        elif operation.kind == "delete":
            assert isinstance(operation.value, int)
            text.delete(operation.index, operation.value)
        else:
            message = f"unknown Loro text operation {operation.kind!r}"
            raise ValueError(message)

    def snapshot(self) -> str:
        return self.doc.get_text("text").to_string()

    def prepare(self, base: object) -> LoroPrepared:
        if base != self._before or self._engine.version() != self._before:
            message = "Loro document changed after this branch was staged"
            raise RuntimeError(message)
        loro = self._engine.module
        self.doc.commit()
        update = self.doc.export(loro.ExportMode.Updates(self._base_vv))
        return LoroPrepared(self._before, update, self._before, self.doc.oplog_frontiers.encode())


class LoroTextEngine:
    """A standalone text adapter for backend comparison tests, separate from the full document engine."""

    backend_id = "loro-text-v1"

    def __init__(self) -> None:
        try:
            import loro
        except ImportError as error:
            message = "install squid-replication[loro] to use LoroTextEngine"
            raise RuntimeError(message) from error
        self.module = loro
        self.doc = loro.LoroDoc()
        self.doc.get_text("text")

    def snapshot(self) -> str:
        return self.doc.get_text("text").to_string()

    def version(self) -> bytes:
        return self.doc.oplog_frontiers.encode()

    def branch(self) -> LoroTextBranch:
        return LoroTextBranch(self)

    def apply(self, prepared: LoroPrepared) -> LoroChangeToken:
        self.doc.import_(prepared.update)
        return LoroChangeToken(prepared.before, prepared.after)

    def prepare_remote(self, update: bytes) -> LoroPrepared:
        before = self.version()
        branch = self.doc.fork()
        branch.import_(update)
        return LoroPrepared(None, update, before, branch.oplog_frontiers.encode())

    def export_since(self, version: object | None = None) -> bytes:
        if version is None:
            return self.doc.export(self.module.ExportMode.Snapshot())
        if not isinstance(version, bytes):
            message = "Loro version must be encoded frontiers"
            raise TypeError(message)
        frontiers = self.module.Frontiers.decode(version)
        vv = self.doc.frontiers_to_vv(frontiers)
        if vv is None:
            message = "Loro version is unavailable"
            raise ValueError(message)
        return self.doc.export(self.module.ExportMode.Updates(vv))

    def plan_inverse(self, token: LoroChangeToken) -> LoroPrepared:
        before = self.module.Frontiers.decode(token.before)
        after = self.module.Frontiers.decode(token.after)
        branch = self.doc.fork()
        branch.peer_id = self.doc.peer_id
        base_vv = self.doc.oplog_vv
        branch.apply_diff(branch.diff(after, before))
        branch.commit()
        update = branch.export(self.module.ExportMode.Updates(base_vv))
        return LoroPrepared(self.version(), update, self.version(), branch.oplog_frontiers.encode())


@dataclass(frozen=True, slots=True)
class LoroOperation:
    """One semantic mutation staged through the production Loro adapter."""

    identity: str
    kind: str
    path: str
    data: Mapping[str, Any]

    @classmethod
    def create(cls, kind: str, path: str, **data: Any) -> LoroOperation:
        """Create a new mutation identity and freeze its payload recursively."""
        return cls(str(uuid.uuid7()), kind, path, _immutable_json_object(data))


@dataclass(frozen=True, slots=True)
class LoroDocumentToken:
    """Semantic operations and causal frontiers needed to undo one action.

    The backend version must match when planning an inverse, and the before frontier
    must remain available after compaction. Retain the token to protect that history.
    """

    before: bytes
    after: bytes
    operations: tuple[LoroOperation, ...]
    shallow_root: bytes
    backend_version: str


class _LoroOperationWire(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    id: str
    kind: str
    path: str
    data: dict[str, JsonValue]

    @field_validator("path")
    @classmethod
    def bounded_path(cls, value: str) -> str:
        if len(value.encode()) > _MAX_PATH_BYTES:
            message = "Loro token operation path exceeds the encoded limit"
            raise ValueError(message)
        return value

    @classmethod
    def from_operation(cls, operation: LoroOperation) -> _LoroOperationWire:
        return cls(
            id=operation.identity,
            kind=operation.kind,
            path=operation.path,
            data={key: _json_value(item) for key, item in operation.data.items()},
        )

    def to_operation(self) -> LoroOperation:
        return LoroOperation(self.id, self.kind, self.path, _immutable_json_object(self.data))


class _LoroTokenWire(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    after: str
    before: str
    operations: list[_LoroOperationWire] = Field(max_length=_MAX_OPERATIONS)
    backend_version: str
    version: int = Field(alias="schema", strict=True, ge=1, le=1)
    shallow_root: str

    @field_validator("after", "before", "shallow_root")
    @classmethod
    def valid_frontier(cls, value: str) -> str:
        try:
            base64.b64decode(value, validate=True)
        except binascii.Error as error:
            message = "Loro token contains corrupt frontier data"
            raise ValueError(message) from error
        return value


@dataclass(frozen=True, slots=True)
class LoroDocumentPrepared:
    base: bytes | None
    update: bytes
    before: bytes
    after: bytes
    operations: tuple[LoroOperation, ...]
    snapshot: ReplicatedSnapshot
    roots: frozenset[str]
    replacement: LoroDoc | None = None


@dataclass(frozen=True, slots=True)
class LoroDocumentInverse:
    operations: tuple[LoroOperation, ...]
    text_update: bytes | None
    text_paths: tuple[str, ...]


def _json_value(value: object) -> Any:
    if isinstance(value, Mapping):
        return {str(key): _json_value(item) for key, item in value.items()}
    if isinstance(value, tuple | list):
        return [_json_value(item) for item in value]
    return value


def _immutable_json(value: object) -> Any:
    if isinstance(value, Mapping):
        return MappingProxyType({str(key): _immutable_json(item) for key, item in value.items()})
    if isinstance(value, tuple | list):
        return tuple(_immutable_json(item) for item in value)
    return value


def _immutable_json_object(value: Mapping[str, object]) -> Mapping[str, Any]:
    return MappingProxyType({key: _immutable_json(item) for key, item in value.items()})


def _token_operations_valid(operations: tuple[LoroOperation, ...]) -> bool:
    if len(operations) > _MAX_OPERATIONS:
        return False
    seen: set[str] = set()
    for operation in operations:
        required = _OPERATION_FIELDS.get(operation.kind)
        if required is None or not required <= operation.data.keys():
            return False
        if not _valid_uuid(operation.identity) or operation.identity in seen:
            return False
        seen.add(operation.identity)
        if not isinstance(operation.path, str) or len(operation.path.encode()) > _MAX_PATH_BYTES:
            return False
        data = operation.data
        if operation.kind == "increment" and (isinstance(data["value"], bool) or not isinstance(data["value"], int)):
            return False
        if operation.kind in {"add", "remove", "restore"} and not isinstance(data["value"], str):
            return False
        if operation.kind in {"remove", "restore"} and not _valid_tags(data["tags"]):
            return False
        if operation.kind == "restore" and not _valid_uuid(data["undoes"]):
            return False
        if operation.kind == "text_insert" and (not _valid_index(data["index"]) or not isinstance(data["value"], str)):
            return False
        if operation.kind == "text_delete" and (not _valid_index(data["index"]) or not _valid_index(data["count"])):
            return False
        if operation.kind.startswith("list_") or operation.kind.startswith("movable_"):
            item_id = data.get("item_id")
            item_ids = data.get("item_ids")
            items = data.get("items")
            if "item_id" in data and not _valid_uuid(item_id):
                return False
            if "item_ids" in data and (
                not isinstance(item_ids, tuple | list) or any(not _valid_uuid(value) for value in item_ids)
            ):
                return False
            if "items" in data and not _valid_items(items):
                return False
        if operation.kind.startswith("map_") and (
            not isinstance(data["key"], str) or not isinstance(data["previous_present"], bool)
        ):
            return False
        if operation.kind.startswith("tree_"):
            if not _valid_uuid(data["node_id"]):
                return False
            key = data.get("key")
            if key is not None and not isinstance(key, str):
                return False
            previous_present = data.get("previous_present")
            if previous_present is not None and not isinstance(previous_present, bool):
                return False
            if operation.kind == "tree_delete" and not _valid_subtree(data["subtree"]):
                return False
    return True


def _valid_index(value: object) -> bool:
    return not isinstance(value, bool) and isinstance(value, int) and value >= 0


def _valid_uuid(value: object) -> TypeGuard[str]:
    return isinstance(value, str) and _UUID.fullmatch(value) is not None


def _valid_tags(value: object) -> TypeGuard[list[str] | tuple[str, ...]]:
    return (
        isinstance(value, list | tuple)
        and 0 < len(value) <= _MAX_CONTAINER_ITEMS
        and all(_valid_uuid(tag) for tag in value)
        and len(set(value)) == len(value)
    )


def _valid_items(value: object) -> bool:
    return isinstance(value, tuple | list) and all(
        isinstance(item, tuple | list) and len(item) == 3 and _valid_uuid(item[0]) and _valid_uuid(item[1])
        for item in value
    )


def _valid_subtree(value: object) -> bool:
    if not isinstance(value, Mapping) or not _valid_uuid(value.get("node_id")):
        return False
    parent_id = value.get("parent_id")
    if parent_id is not None and not _valid_uuid(parent_id):
        return False
    if not _valid_index(value.get("index")) or not isinstance(value.get("metadata"), Mapping):
        return False
    children = value.get("children")
    return isinstance(children, tuple | list) and all(_valid_subtree(child) for child in children)


def _root_name(kind: str, path: str) -> str:
    encoded = base64.urlsafe_b64encode(path.encode()).decode().rstrip("=")
    return f"{_ROOT_PREFIX}{kind}${encoded}"


def _parse_root(name: str) -> tuple[str, str]:
    _, _, kind, encoded = name.split("$", 3)
    padding = "=" * (-len(encoded) % 4)
    raw = base64.urlsafe_b64decode(encoded + padding)
    path = raw.decode()
    if len(raw) > _MAX_PATH_BYTES or name != _root_name(kind, path):
        message = "Loro root has an oversized or noncanonical path"
        raise ValueError(message)
    return kind, path


def _lineage(identity: str | None) -> int:
    return -1 if identity is None else uuid.UUID(identity).int


def _lineage_from_frontier(frontier: bytes) -> int:
    return int.from_bytes(frontier[:16], "big")


def _authority_of(values: Mapping[str, LoroValue], key: str) -> str | None:
    """Return the recorded operation identity, or None for an absent or malformed claim."""
    value = values.get(key)
    return value if isinstance(value, str) else None


def _map_contents(value: LoroValue) -> dict[str, LoroValue]:
    """Narrow a map's generic LoroValue result to the dictionary its callers require.

    Loro's get_value annotation covers every container type, even when the receiver
    is a map. Keeping the check here avoids repeating that narrowing at each use.
    """
    if not isinstance(value, dict):
        message = f"expected a Loro map, got {type(value).__name__}"
        raise TypeError(message)
    return value


def _freeze_map_value(value: object) -> LoroValue:
    # `thaw_value` is documented to return the mutable shape Loro accepts; it is declared
    # `object` only because `model` is backend-neutral and cannot name Loro's union.
    return cast("LoroValue", thaw_value(freeze_value(value)))


def _register_value(operation: LoroOperation, value: object, *, present: bool) -> dict[str, LoroValue]:
    return {
        "$squid": 1,
        "authority": operation.identity,
        "present": present,
        "value": _freeze_map_value(value) if present else None,
    }


def _decode_register(value: object) -> tuple[str, bool, object] | None:
    if not isinstance(value, dict) or "value" not in value:
        return None
    authority = value.get("authority")
    present = value.get("present")
    if value.get("$squid") != 1 or not _valid_uuid(authority) or not isinstance(present, bool):
        return None
    return authority, present, value.get("value")


def _item_value(operation: LoroOperation, item_id: str, value: object) -> dict[str, LoroValue]:
    return {
        "$squid": 1,
        "authority": operation.identity,
        "id": item_id,
        "value": _freeze_map_value(value),
    }


def _decode_item(value: object) -> tuple[str, str, object] | None:
    if not isinstance(value, dict) or "value" not in value or value.get("$squid") != 1:
        return None
    item_id = value.get("id")
    authority = value.get("authority")
    if not _valid_uuid(item_id) or not _valid_uuid(authority):
        return None
    return item_id, authority, value.get("value")


def _authority_root(kind: str, path: str) -> str:
    return _root_name(f"{kind}-authority", path)


type _Item = tuple[str, str, object]
"""A logical item ID, the operation that wrote its value, and the value."""


def _visible_items(container: Any, authorities: Mapping[str, object]) -> list[tuple[int, _Item]]:
    """Expose only list entries matching the winning operation for their logical item ID.

    Concurrent replacements can leave multiple physical entries; the authority map
    selects one visible value consistently across replicas.
    """
    return [(index, item) for index, item in _items(container) if authorities.get(item[0]) == item[1]]


def _movable_items(container: Any, authorities: Mapping[str, object]) -> list[tuple[int, _Item]]:
    """Expose one entry for each logical item of a movable list.

    Undoing a deletion inserts a new entry, since Loro cannot revive the old one. If a peer
    moved or restored the item meanwhile, the merge keeps both. Show the entry the winning
    operation wrote. When that operation was a move, which writes no value, show the newest.
    """
    shown: dict[str, tuple[int, _Item]] = {}
    for index, item in _items(container):
        other = shown.get(item[0])
        winner = authorities.get(item[0])
        if other is None or (item[1] == winner, item[1]) > (other[1][1] == winner, other[1][1]):
            shown[item[0]] = index, item
    return sorted(shown.values(), key=lambda entry: entry[0])


def _items(container: Any) -> list[tuple[int, _Item]]:
    values = container.get_deep_value()
    if not isinstance(values, list):
        return []
    return [(index, item) for index, value in enumerate(values) if (item := _decode_item(value)) is not None]


def _find_item(visible: list[tuple[int, _Item]], item_id: object) -> int | None:
    """Return the item's position among the visible items."""
    return next((index for index, (_, item) in enumerate(visible) if item[0] == item_id), None)


def _require_item(visible: list[tuple[int, _Item]], item_id: str) -> int:
    index = _find_item(visible, item_id)
    if index is None:
        message = f"list item {item_id!r} is unavailable"
        raise ValueError(message)
    return index


def _anchors(visible: list[tuple[int, _Item]], index: int, count: int = 1) -> tuple[str | None, str | None]:
    after = index + count
    return (
        visible[index - 1][1][0] if index > 0 else None,
        visible[after][1][0] if after < len(visible) else None,
    )


def _anchor_index(visible: list[tuple[int, _Item]], before_id: object, after_id: object) -> int:
    """Restore relative position before the surviving right neighbor, then after the left, or append."""
    if (index := _find_item(visible, after_id)) is not None:
        return index
    if (index := _find_item(visible, before_id)) is not None:
        return index + 1
    return len(visible)


def _native_index(container: Any, visible: list[tuple[int, _Item]], index: int) -> int:
    """Convert a position among the visible items to one among all native entries."""
    if index > len(visible):
        message = f"list index {index} is out of range"
        raise ValueError(message)
    return len(container) if index == len(visible) else visible[index][0]


class _LogicalTree:
    """Read a native tree by logical node ID, showing each node once.

    Undoing a deletion creates a new native node, since Loro cannot revive the old one. If a
    peer moved or restored the node meanwhile, the merge keeps both. The newest native node is
    shown, and children of the others are shown under it so that none are lost.
    """

    def __init__(self, tree: Any) -> None:
        self._tree = tree
        self._logical: dict[tuple[int, int], str] = {}
        self.copies: dict[str, list[TreeID]] = {}
        placed: list[tuple[str, TreeID, TreeID | None]] = []
        pending: list[tuple[TreeID, TreeID | None]] = [(node, None) for node in reversed(tree.roots)]
        while pending:
            native, parent = pending.pop()
            logical = _map_contents(tree.get_meta(native).get_value()).get("$id")
            if not _valid_uuid(logical):
                message = "Loro tree contains an invalid node identity"
                raise TypeError(message)
            placed.append((logical, native, parent))
            self._logical[_tree_key(native)] = logical
            self.copies.setdefault(logical, []).append(native)
            pending.extend((child, native) for child in reversed(tree.children(native) or ()))
        self.nodes = {logical: max(copies, key=_tree_key) for logical, copies in self.copies.items()}
        self.parents: dict[str, str | None] = {}
        adopted: list[str] = []
        own: list[str] = []
        for logical, native, parent in placed:
            if native != self.nodes[logical]:
                continue
            owner = None if parent is None else self._logical[_tree_key(parent)]
            self.parents[logical] = owner
            (own if owner is None or parent == self.nodes[owner] else adopted).append(logical)
        if len(placed) != len(self.nodes):
            self._break_cycles()
        # Children of hidden copies come first, so that appending a child still puts it last.
        self.children: dict[str | None, list[str]] = {}
        for logical in (*adopted, *own):
            self.children.setdefault(self.parents[logical], []).append(logical)

    def _break_cycles(self) -> None:
        # Two nodes can each be shown inside a hidden copy of the other. Every replica
        # visits them in the same order and so detaches the same one.
        for logical in sorted(self.parents):
            seen: set[str] = set()
            current: str | None = logical
            while current is not None and current not in seen:
                seen.add(current)
                current = self.parents[current]
            if current is not None:
                self.parents[current] = None

    def require(self, logical: str) -> TreeID:
        native = self.nodes.get(logical)
        if native is None:
            message = f"tree node {logical!r} is unavailable"
            raise ValueError(message)
        return native

    def index(self, logical: str) -> int:
        return self.children[self.parents[logical]].index(logical)

    def subtree(self, logical: str, index: int) -> dict[str, Any]:
        metadata = _map_contents(self._tree.get_meta(self.nodes[logical]).get_value())
        return {
            "node_id": logical,
            "parent_id": self.parents[logical],
            "index": index,
            "metadata": {key: value for key, value in metadata.items() if key != "$id"},
            "children": [self.subtree(child, i) for i, child in enumerate(self.children.get(logical, ()))],
        }

    def native_index(self, parent: str | None, index: int, *, moving: str | None = None) -> int:
        """Convert a position among the shown siblings to one among their native siblings."""
        siblings = [child for child in self.children.get(parent, ()) if child != moving]
        if index > len(siblings):
            message = f"tree index {index} is out of range"
            raise ValueError(message)
        native = self._tree.roots if parent is None else self._tree.children(self.nodes[parent]) or ()
        if moving is not None:
            native = [node for node in native if node != self.nodes[moving]]
        shown = [i for i, node in enumerate(native) if self.nodes[self._logical[_tree_key(node)]] == node]
        index = max(0, index - (len(siblings) - len(shown)))
        return shown[index] if index < len(shown) else len(native)

    def delete(self, logical: str) -> None:
        """Delete a node and its descendants, including copies that would otherwise reappear."""
        pending = [logical]
        while pending:
            node = pending.pop()
            pending.extend(self.children.get(node, ()))
            for native in self.copies[node]:
                if not self._tree.is_node_deleted(native):
                    self._tree.delete(native)


def _tree_key(node: TreeID) -> tuple[int, int]:
    return node.counter, node.peer


def _restore_tree_subtree(
    tree: Any, parent: TreeID | None, index: int, subtree: Mapping[str, Any], operation: LoroOperation
) -> None:
    created = tree.create_at(index, parent)
    metadata = tree.get_meta(created)
    metadata.insert("$id", subtree["node_id"])
    for key, value in subtree["metadata"].items():
        register = _freeze_map_value(value)
        metadata.insert(
            key,
            register if _decode_register(register) is not None else _register_value(operation, value, present=True),
        )
    for child in subtree["children"]:
        _restore_tree_subtree(tree, created, child["index"], child, operation)


class LoroDocumentBranch:
    """An isolated Loro branch discarded unless its exact base commits."""

    def __init__(self, engine: LoroEngine) -> None:
        self._engine = engine
        self.doc = engine.doc.fork()
        self.doc.peer_id = engine.peer_id
        self._base_vv = engine.doc.oplog_vv
        self._before = engine.version()
        self._operations: list[LoroOperation] = []

    @property
    def base(self) -> bytes:
        return self._before

    def stage(self, kind: str, path: str, **data: Any) -> None:
        if not isinstance(path, str) or len(path.encode()) > _MAX_PATH_BYTES:
            message = "replicated paths must be strings no longer than 512 encoded bytes"
            raise ValueError(message)
        if kind == "discard":
            container = self.doc.try_get_map(_root_name("set", path))
            if container is None:
                return
            live = _visible_additions(_map_contents(container.get_value()))
            tags = tuple(sorted(tag for tag, value in live.items() if value == data["value"]))
            if not tags:
                return
            kind = "remove"
            data["tags"] = tags
        self.apply(LoroOperation.create(kind, path, **data))

    def apply(self, operation: LoroOperation) -> None:
        try:
            applied = self._apply(operation)
        except BaseException as error:
            if type(error) is BaseException:
                message = f"Loro rejected staged {operation.kind!r} operation"
                raise ValueError(message) from error
            raise
        self._operations.append(applied)

    def _apply(self, operation: LoroOperation) -> LoroOperation:
        """Apply to the isolated branch and capture prior values and identities needed for selective undo."""
        data = dict(operation.data)
        if operation.kind == "increment":
            container = self.doc.get_map(_root_name("counter", operation.path))
            peer = str(self._engine.peer_id)
            current = _map_contents(container.get_value()).get(peer, "0")
            if not isinstance(current, str):
                message = f"counter {operation.path!r} contains a malformed peer total"
                raise TypeError(message)
            container.insert(peer, str(int(current) + data["value"]))
        elif operation.kind == "add":
            self.doc.get_map(_root_name("set", operation.path)).insert(f"a:{operation.identity}", data["value"])
        elif operation.kind == "remove":
            self.doc.get_map(_root_name("set", operation.path)).insert(
                f"r:{operation.identity}",
                {"tags": list(data["tags"]), "value": data["value"]},
            )
        elif operation.kind == "restore":
            self.doc.get_map(_root_name("set", operation.path)).insert(
                f"u:{operation.identity}",
                {"removal": data["undoes"], "tags": list(data["tags"]), "value": data["value"]},
            )
        elif operation.kind == "text_insert":
            self.doc.get_text(_root_name("text", operation.path)).insert(data["index"], data["value"])
        elif operation.kind == "text_delete":
            self.doc.get_text(_root_name("text", operation.path)).delete(data["index"], data["count"])
        elif operation.kind.startswith("list_"):
            self._apply_list(operation, data)
        elif operation.kind.startswith("movable_"):
            self._apply_movable(operation, data)
        elif operation.kind in {"map_set", "map_delete", "map_restore"}:
            container = self.doc.get_map(_root_name("map", operation.path))
            key = data["key"]
            current = _decode_register(_map_contents(container.get_value()).get(key))
            if "previous_present" not in data:
                data["previous_present"] = current is not None and current[1]
                data["previous_value"] = None if current is None else current[2]
            present = operation.kind != "map_delete" and bool(data.get("present", True))
            container.insert(key, _register_value(operation, data.get("value"), present=present))
        elif operation.kind.startswith("tree_"):
            self._apply_tree(operation, data)
        else:
            message = f"unknown Loro operation {operation.kind!r}"
            raise ValueError(message)
        return LoroOperation(operation.identity, operation.kind, operation.path, _immutable_json_object(data))

    def _apply_list(self, operation: LoroOperation, data: dict[str, Any]) -> None:
        container = self.doc.get_list(_root_name("list", operation.path))
        authority = self.doc.get_map(_authority_root("list", operation.path))
        visible = _visible_items(container, _map_contents(authority.get_value()))
        if operation.kind == "list_insert":
            item_id = str(data.get("item_id") or uuid.uuid7())
            data["item_id"] = item_id
            container.insert(
                _native_index(container, visible, data["index"]), _item_value(operation, item_id, data["value"])
            )
            authority.insert(item_id, operation.identity)
        elif operation.kind in {"list_delete", "list_delete_ids"}:
            if operation.kind == "list_delete":
                start = data["index"]
                _native_index(container, visible, start)
                positions = list(range(start, min(start + data["count"], len(visible))))
            else:
                positions = [index for index, (_, item) in enumerate(visible) if item[0] in data["item_ids"]]
            if positions:
                data["before_id"], data["after_id"] = _anchors(visible, positions[0], len(positions))
            data["items"] = [visible[index][1] for index in positions]
            for index in reversed(positions):
                native, item = visible[index]
                authority.insert(item[0], operation.identity)
                container.delete(native, 1)
        elif operation.kind == "list_restore":
            index = _native_index(
                container, visible, _anchor_index(visible, data.get("before_id"), data.get("after_id"))
            )
            for offset, (item_id, _, value) in enumerate(data["items"]):
                container.insert(index + offset, _item_value(operation, item_id, value))
                authority.insert(item_id, operation.identity)
            data["item_ids"] = [item[0] for item in data["items"]]
        elif operation.kind in {"list_replace", "list_replace_by_id"}:
            by_id = operation.kind == "list_replace_by_id"
            native, item = visible[_require_item(visible, data["item_id"]) if by_id else data["index"]]
            item_id, previous_authority, previous_value = item
            data.update(item_id=item_id, previous_authority=previous_authority, previous_value=previous_value)
            container.delete(native, 1)
            container.insert(native, _item_value(operation, item_id, data["value"]))
            authority.insert(item_id, operation.identity)
        else:
            message = f"unknown Loro operation {operation.kind!r}"
            raise ValueError(message)

    def _apply_movable(self, operation: LoroOperation, data: dict[str, Any]) -> None:
        container = self.doc.get_movable_list(_root_name("movable", operation.path))
        authority = self.doc.get_map(_authority_root("movable", operation.path))
        visible = _movable_items(container, _map_contents(authority.get_value()))
        if operation.kind in {"movable_insert", "movable_restore"}:
            if operation.kind == "movable_insert":
                index = data["index"]
                items = [(data["item_id"], operation.identity, data["value"])]
            else:
                index = _anchor_index(visible, data.get("before_id"), data.get("after_id"))
                items = data["items"]
                data["item_ids"] = [item[0] for item in items]
            native = _native_index(container, visible, index)
            for offset, (item_id, _, value) in enumerate(items):
                if _find_item(visible, item_id) is not None:
                    message = f"movable item {item_id!r} already exists"
                    raise ValueError(message)
                container.insert(native + offset, _item_value(operation, item_id, value))
                authority.insert(item_id, operation.identity)
            return

        if operation.kind in {"movable_delete", "movable_delete_ids"}:
            item_ids = [data["item_id"]] if operation.kind == "movable_delete" else data["item_ids"]
            positions = [_require_item(visible, item_id) for item_id in item_ids]
            data.update(item_ids=item_ids, items=[visible[index][1] for index in positions])
            if positions:
                data["before_id"], data["after_id"] = _anchors(visible, positions[0])
            # Hidden copies must go too, or one of them would take the deleted item's place.
            for native, item in reversed(_items(container)):
                if item[0] in item_ids:
                    container.delete(native, 1)
            for item_id in item_ids:
                authority.insert(item_id, operation.identity)
            return

        item_id = data["item_id"]
        index = _require_item(visible, item_id)
        native, item = visible[index]
        if operation.kind in {"movable_move", "movable_move_between"}:
            data["previous_before_id"], data["previous_after_id"] = _anchors(visible, index)
            others = visible[:index] + visible[index + 1 :]
            if operation.kind == "movable_move":
                target = data["index"]
            else:
                target = _anchor_index(others, data.get("before_id"), data.get("after_id"))
            target = _native_index(container, others, target)
            # mov() takes the final position, after the item has left its old one.
            target = target - 1 if target > native else target
            container.mov(native, target)
            if sum(copy[0] == item_id for _, copy in _items(container)) > 1:
                # Rewrite the value so the move claims this copy rather than the newest one.
                container.set(target, _item_value(operation, item_id, item[2]))
        elif operation.kind in {"movable_replace", "movable_replace_by_id"}:
            data.update(previous_authority=item[1], previous_value=item[2])
            container.set(native, _item_value(operation, item_id, data["value"]))
        else:
            message = f"unknown Loro operation {operation.kind!r}"
            raise ValueError(message)
        authority.insert(item_id, operation.identity)

    def _apply_tree(self, operation: LoroOperation, data: dict[str, Any]) -> None:
        tree = self.doc.get_tree(_root_name("tree", operation.path))
        authority = self.doc.get_map(_authority_root("tree", operation.path))
        node_id = data["node_id"]
        if operation.kind == "tree_create":
            parent_id, index = data["parent_id"], data["index"]
            # Appending a new root needs no lookup. An ID that was used before has an authority.
            if parent_id is None and index is None and authority.get(node_id) is None:
                created = tree.create(None)
            else:
                view = _LogicalTree(tree)
                parent = None if parent_id is None else view.require(parent_id)
                if node_id in view.nodes:
                    message = f"tree node {node_id!r} already exists"
                    raise ValueError(message)
                if index is None:
                    created = tree.create(parent)
                else:
                    created = tree.create_at(view.native_index(parent_id, index), parent)
            metadata = tree.get_meta(created)
            metadata.insert("$id", node_id)
            for key, value in data["metadata"].items():
                metadata.insert(key, _register_value(operation, value, present=True))
            authority.insert(node_id, operation.identity)
            return

        view = _LogicalTree(tree)
        if operation.kind == "tree_restore":
            subtree = data["subtree"]
            parent_id = subtree["parent_id"]
            parent = None if parent_id is None else view.require(parent_id)
            pending = [subtree]
            while pending:
                node = pending.pop()
                if node["node_id"] in view.nodes:
                    message = f"tree node {node['node_id']!r} already exists"
                    raise ValueError(message)
                pending.extend(node["children"])
            _restore_tree_subtree(tree, parent, view.native_index(parent_id, subtree["index"]), subtree, operation)
            authority.insert(node_id, operation.identity)
            return

        target = view.require(node_id)
        if operation.kind in {"tree_metadata", "tree_metadata_restore"}:
            metadata = tree.get_meta(target)
            current = _decode_register(_map_contents(metadata.get_value()).get(data["key"]))
            data.update(
                previous_present=current is not None and current[1],
                previous_value=None if current is None else current[2],
            )
            metadata.insert(
                data["key"], _register_value(operation, data.get("value"), present=data.get("present", True))
            )
            return

        if operation.kind in {"tree_move", "tree_move_between"}:
            data.update(previous_parent_id=view.parents[node_id], previous_index=view.index(node_id))
            parent_id = data["parent_id"]
            parent = None if parent_id is None else view.require(parent_id)
            ancestor = parent_id
            while ancestor is not None:
                if ancestor == node_id:
                    message = f"tree node {node_id!r} cannot move into its own descendants"
                    raise ValueError(message)
                ancestor = view.parents[ancestor]
            if data.get("index") is None:
                tree.mov(target, parent)
            else:
                tree.mov_to(target, view.native_index(parent_id, data["index"], moving=node_id), parent)
        elif operation.kind == "tree_delete":
            data["subtree"] = view.subtree(node_id, view.index(node_id))
            view.delete(node_id)
        else:
            message = f"unknown Loro tree operation {operation.kind!r}"
            raise ValueError(message)
        authority.insert(node_id, operation.identity)

    def snapshot(self) -> ReplicatedSnapshot:
        return _snapshot(self.doc, self._engine.root_types)

    def prepare(self, base: object) -> LoroDocumentPrepared:
        if base != self._before or self._engine.version() != self._before:
            message = "Loro document changed after this branch was staged"
            raise RuntimeError(message)
        try:
            self.doc.commit()
            snapshot = self.snapshot()
            update = self.doc.export(self._engine.module.ExportMode.Updates(self._base_vv))
        except BaseException as error:
            if type(error) is BaseException:
                message = "Loro failed to encode an isolated staged update"
                raise ReplicationBackendIntegrityError(message) from error
            raise
        if len(update) > MAX_UPDATE_BYTES:
            message = "Loro update exceeds the maximum encoded size"
            raise ValueError(message)
        if len(self._operations) > _MAX_OPERATIONS:
            message = "Loro action exceeds the maximum operation count"
            raise ValueError(message)
        return LoroDocumentPrepared(
            self._before,
            update,
            self._before,
            self.doc.oplog_frontiers.encode(),
            tuple(self._operations),
            snapshot,
            frozenset(_map_contents(self.doc.get_value())),
        )

    def stage_inverse(self, inverse: object) -> None:
        if not isinstance(inverse, LoroDocumentInverse):
            message = "Loro inverse has the wrong backend type"
            raise TypeError(message)
        if inverse.text_update is not None:
            try:
                status = self.doc.import_(inverse.text_update)
            except BaseException as error:
                if type(error) is BaseException:
                    message = "Loro rejected a planned text inverse"
                    raise ReplicationBackendIntegrityError(message) from error
                raise
            if status.pending is not None:
                message = "Loro text inverse requires unavailable history"
                raise ReplicationBackendIntegrityError(message)
            self._operations.extend(LoroOperation.create("text_diff", path) for path in inverse.text_paths)
        for operation in inverse.operations:
            self.apply(operation)


def _snapshot(document: Any, root_types: Mapping[str, type]) -> ReplicatedSnapshot:
    """Validate size and container shapes while copying Loro values into public immutable snapshots."""
    deep = document.get_deep_value()
    if not isinstance(deep, dict):
        message = "Loro document root is not an object"
        raise TypeError(message)
    if len(deep) > _MAX_ROOTS:
        message = f"Loro document exceeds the {_MAX_ROOTS}-container limit"
        raise ValueError(message)
    if len(json.dumps(deep, separators=(",", ":")).encode()) > _MAX_SNAPSHOT_BYTES:
        message = "Loro document exceeds the immutable snapshot size limit"
        raise ValueError(message)
    counters: dict[str, int] = {}
    sets: dict[str, Iterable[str]] = {}
    texts: dict[str, str] = {}
    lists: dict[str, tuple[object, ...]] = {}
    movable: dict[str, tuple[ReplicatedItem, ...]] = {}
    maps: dict[str, dict[str, object]] = {}
    trees: dict[str, ReplicatedTreeSnapshot] = {}
    # Typed getters may create a second, empty container when a peer used
    # the wrong native type. Validate the original root IDs before reading.
    roots = document.get_value()
    for root in deep:
        kind, path = _parse_root(root)
        expected = root_types.get(kind)
        if expected is None or not isinstance(roots[root].container_type, expected):
            message = f"invalid Loro container kind for {root!r}"
            raise TypeError(message)
        if kind == "counter":
            peers = _map_contents(document.get_map(root).get_value())
            if len(peers) > _MAX_CONTAINER_ITEMS:
                message = f"counter {path!r} exceeds the peer limit"
                raise ValueError(message)
            total = 0
            for peer, value in peers.items():
                if (
                    not 1 <= len(peer) <= 20
                    or not peer.isascii()
                    or not peer.isdecimal()
                    or peer.startswith("0")
                    or int(peer) >= 2**64
                    or not isinstance(value, str)
                    or str(amount := int(value)) != value
                ):
                    message = f"counter {path!r} contains a malformed peer total"
                    raise TypeError(message)
                total += amount
            counters[path] = total
        elif kind.endswith("-authority"):
            authorities = _map_contents(document.get_map(root).get_value())
            if len(authorities) > _MAX_CONTAINER_ITEMS or any(
                not _valid_uuid(key) or not _valid_uuid(owner) for key, owner in authorities.items()
            ):
                message = f"{kind} {path!r} contains malformed or excessive ownership claims"
                raise TypeError(message)
        elif kind == "set":
            visible = _visible_additions(document.get_map(root).get_value())
            sets[path] = visible.values()
        elif kind == "text":
            texts[path] = document.get_text(root).to_string()
        elif kind == "list":
            value = document.get_list(root).get_deep_value()
            assert isinstance(value, list)
            if len(value) > _MAX_CONTAINER_ITEMS:
                message = f"list {path!r} exceeds the item limit"
                raise ValueError(message)
            decoded = [_decode_item(item) for item in value]
            if any(item is None for item in decoded):
                message = f"list {path!r} contains a malformed item"
                raise TypeError(message)
            authorities = document.get_map(_authority_root("list", path)).get_value()
            lists[path] = tuple(item[2] for item in decoded if item is not None and authorities.get(item[0]) == item[1])
        elif kind == "movable":
            value = document.get_movable_list(root).get_deep_value()
            assert isinstance(value, list)
            if len(value) > _MAX_CONTAINER_ITEMS:
                message = f"movable list {path!r} exceeds the item limit"
                raise ValueError(message)
            if any(_decode_item(item) is None for item in value):
                message = f"movable list {path!r} contains a malformed item"
                raise TypeError(message)
            authorities = _map_contents(document.get_map(_authority_root("movable", path)).get_value())
            movable[path] = tuple(
                ReplicatedItem(uuid.UUID(item[0]), item[2])
                for _, item in _movable_items(document.get_movable_list(root), authorities)
            )
        elif kind == "map":
            value = document.get_map(root).get_value()
            if len(value) > _MAX_CONTAINER_ITEMS:
                message = f"map {path!r} exceeds the item limit"
                raise ValueError(message)
            entries: dict[str, object] = {}
            for key, encoded in value.items():
                register = _decode_register(encoded)
                if register is None:
                    message = f"map {path!r} contains a malformed register"
                    raise ValueError(message)
                if register[1]:
                    entries[key] = register[2]
            maps[path] = entries
        elif kind == "tree":
            trees[path] = _tree_snapshot(document.get_tree(root), path)
    return ReplicatedSnapshot(
        counters=counters, sets=sets, texts=texts, lists=lists, movable_lists=movable, maps=maps, trees=trees
    )


def _tree_snapshot(tree: Any, path: str) -> ReplicatedTreeSnapshot:
    if len(tree.nodes()) > _MAX_CONTAINER_ITEMS:
        message = f"tree {path!r} exceeds the node limit"
        raise ValueError(message)
    view = _LogicalTree(tree)
    nodes: dict[uuid.UUID, ReplicatedTreeNode] = {}
    for logical, copies in view.copies.items():
        for native in copies:
            node_metadata: dict[str, object] = {}
            for key, encoded in _map_contents(tree.get_meta(native).get_value()).items():
                if key == "$id":
                    continue
                register = _decode_register(encoded)
                if register is None:
                    message = f"tree {path!r} contains malformed metadata"
                    raise TypeError(message)
                if register[1]:
                    node_metadata[key] = register[2]
            if native != view.nodes[logical]:
                continue
            parent = view.parents[logical]
            node_id = uuid.UUID(logical)
            nodes[node_id] = ReplicatedTreeNode(
                node_id,
                None if parent is None else uuid.UUID(parent),
                map(uuid.UUID, view.children.get(logical, ())),
                node_metadata,
            )
    return ReplicatedTreeSnapshot(map(uuid.UUID, view.children.get(None, ())), nodes)


def _visible_additions(entries: Mapping[str, LoroValue]) -> dict[str, str]:
    """Index live add tags so a discard never claims an earlier removal's tags."""
    if len(entries) > _MAX_CONTAINER_ITEMS:
        message = "Loro set exceeds the marker limit"
        raise ValueError(message)
    additions: dict[str, str] = {}
    removals: dict[str, list[str] | tuple[str, ...]] = {}
    cancelled: set[str] = set()
    for key, value in entries.items():
        kind, _, identity = key.partition(":")
        if kind not in {"a", "r", "u"} or not _valid_uuid(identity):
            message = "Loro set contains a malformed marker"
            raise TypeError(message)
        if kind == "a":
            if not isinstance(value, str):
                message = "Loro set contains a malformed addition"
                raise TypeError(message)
            additions[identity] = value
            continue
        if (
            not isinstance(value, dict)
            or not isinstance(item := value.get("value"), str)
            or not _valid_tags(tags := value.get("tags"))
            or any(entries.get(f"a:{tag}") != item for tag in tags)
        ):
            message = "Loro set marker does not match its additions"
            raise TypeError(message)
        if kind == "r":
            removals[identity] = tags
        else:
            removal = value.get("removal")
            if not _valid_uuid(removal) or entries.get(f"r:{removal}") != {"value": item, "tags": tags}:
                message = "Loro set restoration does not match its removal"
                raise TypeError(message)
            cancelled.add(removal)
    for removal, tags in removals.items():
        if removal not in cancelled:
            for tag in tags:
                additions.pop(tag, None)
    return additions


@dataclass(frozen=True, slots=True)
class LoroBackend:
    """Create document engines sharing one Loro peer identity for a replica incarnation.

    A zero peer_id selects a random nonzero identity. Distinct concurrent replicas must
    use distinct peer IDs, independently of their host-facing replica_id strings.
    """

    peer_id: int = 0
    backend_id = "loro-document-v1"

    def __post_init__(self) -> None:
        if self.peer_id == 0:
            object.__setattr__(self, "peer_id", secrets.randbits(64) or 1)

    def open_engine(self, replica_id: str, document_id: str) -> LoroEngine:
        return LoroEngine(replica_id, self.peer_id)


class _UndoIndex:
    """Resolve ownership against one committed revision for a single inverse plan."""

    def __init__(self, doc: LoroDoc) -> None:
        self.doc = doc
        self._maps: dict[str, dict[str, LoroValue]] = {}
        self._lists: dict[str, dict[str, str]] = {}
        # Targets whose newest write in this action has been checked. The action's
        # earlier writes to them were superseded by itself, not by someone else.
        self._owned: set[tuple[str, str]] = set()
        # Moving an item claims it without writing its value, so values are checked separately.
        self._owned_values: set[tuple[str, str]] = set()
        self._trees: dict[str, _LogicalTree] = {}

    def entries(self, root: str) -> dict[str, LoroValue]:
        if root not in self._maps:
            self._maps[root] = _map_contents(self.doc.get_map(root).get_value())
        return self._maps[root]

    def tree(self, path: str) -> _LogicalTree:
        if path not in self._trees:
            self._trees[path] = _LogicalTree(self.doc.get_tree(_root_name("tree", path)))
        return self._trees[path]

    def conflict(
        self,
        operation: LoroOperation,
        item_ids: list[str] | tuple[str, ...],
        *,
        present: bool,
    ) -> ConflictDetail | None:
        """Check that this action made the last write to each item, visiting its newest operation first."""
        path = operation.path
        kind = operation.kind.partition("_")[0]
        authority = self.entries(_authority_root(kind, path))
        root = _root_name(kind, path)
        visible: Mapping[str, object]
        if kind == "tree":
            visible = self.tree(path).nodes
        else:
            if root not in self._lists:
                shown = (
                    _visible_items(self.doc.get_list(root), authority)
                    if kind == "list"
                    else _movable_items(self.doc.get_movable_list(root), authority)
                )
                self._lists[root] = {item[0]: item[1] for _, item in shown}
            visible = self._lists[root]
        check_value = present and kind == "movable" and operation.kind not in {"movable_move", "movable_move_between"}
        for item_id in item_ids:
            target = root, item_id
            actual = _authority_of(authority, item_id)
            lost = target not in self._owned and (actual != operation.identity or (item_id in visible) != present)
            if check_value and target not in self._owned_values:
                lost = lost or visible.get(item_id) != operation.identity
            if lost:
                return ConflictDetail(f"replicated:{path}:{item_id}", _lineage(operation.identity), _lineage(actual))
            self._owned.add(target)
            if check_value or not present:
                self._owned_values.add(target)
        return None

    def own_deleted(self, operation: LoroOperation) -> None:
        """Skip checks on what this action did inside a subtree before deleting it. Restoring brings it all back."""
        root = _root_name("tree", operation.path)
        pending = [operation.data["subtree"]]
        while pending:
            node = pending.pop()
            self._owned.add((root, node["node_id"]))
            self._owned.update((root, f"{node['node_id']}:{key}") for key in node["metadata"])
            pending.extend(node["children"])

    def register_conflict(
        self, operation: LoroOperation, root: str, value: LoroValue, label: str
    ) -> ConflictDetail | None:
        """Check that this action made the last write to a map key or tree metadata key."""
        target = root, label
        current = _decode_register(value)
        actual = None if current is None else current[0]
        if target not in self._owned and actual != operation.identity:
            return ConflictDetail(
                f"replicated:{operation.path}:{label}", _lineage(operation.identity), _lineage(actual)
            )
        self._owned.add(target)
        return None


class LoroEngine:
    """Replicate all public container types while keeping native containers private.

    Counters use per-peer decimal totals to preserve arbitrary-size Python integers.
    Registers and logical items retain the writing operation's identity so selective
    undo can detect later changes instead of overwriting them.
    """

    backend_id = LoroBackend.backend_id
    max_checkpoint_bytes = MAX_CHECKPOINT_BYTES
    container_kinds = frozenset({"counter", "set", "text", "list", "movable", "map", "tree"})

    def __init__(self, replica_id: str, peer_id: int) -> None:
        try:
            import loro
        except ImportError as error:
            message = "install squid-replication[loro] to use LoroBackend"
            raise RuntimeError(message) from error
        self.module = loro
        self.replica_id = str.__str__(replica_id)
        self.peer_id = peer_id
        self.doc = loro.LoroDoc()
        self.doc.peer_id = peer_id
        self.backend_version = distribution_version("loro")
        self._retentions: dict[uuid.UUID, bytes] = {}
        self.root_types: dict[str, type] = {
            "counter": loro.ContainerType.Map,
            "set": loro.ContainerType.Map,
            "map": loro.ContainerType.Map,
            "list": loro.ContainerType.List,
            "movable": loro.ContainerType.MovableList,
            "text": loro.ContainerType.Text,
            "tree": loro.ContainerType.Tree,
            "list-authority": loro.ContainerType.Map,
            "movable-authority": loro.ContainerType.Map,
            "tree-authority": loro.ContainerType.Map,
        }

    def snapshot(self) -> ReplicatedSnapshot:
        return _snapshot(self.doc, self.root_types)

    def version(self) -> bytes:
        return self.doc.oplog_frontiers.encode()

    def branch(self) -> LoroDocumentBranch:
        return LoroDocumentBranch(self)

    def apply(self, prepared: LoroDocumentPrepared) -> ReplicatedSnapshot | None:
        if prepared.replacement is not None:
            self.doc = prepared.replacement
            return prepared.snapshot
        try:
            self.doc.import_(prepared.update)
        except BaseException as error:
            if type(error) is BaseException:
                message = "Loro rejected an update after it passed isolated preparation"
                raise ReplicationBackendIntegrityError(message) from error
            raise

        # A typed getter on the branch can create an empty root, for
        # example on discard of a missing value. Such roots do not travel
        # in the update. Fall back to a lazy read if the root sets differ.
        if prepared.roots != _map_contents(self.doc.get_value()).keys():
            return None
        return prepared.snapshot

    def _is_checkpoint(self, update: bytes) -> bool:
        try:
            meta = self.doc.decode_import_blob_meta(update, check_checksum=True)
        except BaseException as error:
            if type(error) is BaseException:
                message = "Loro update metadata is corrupt or incompatible"
                raise ReplicationCorruptUpdateError(message) from error
            raise
        return meta.mode in (self.module.EncodedBlobMode.Snapshot, self.module.EncodedBlobMode.ShallowSnapshot)

    def prepare_remote(self, update: bytes) -> LoroDocumentPrepared:
        if len(update) > self.max_checkpoint_bytes or (
            len(update) > MAX_UPDATE_BYTES and not self._is_checkpoint(update)
        ):
            message = "Loro update exceeds the maximum encoded size"
            raise ValueError(message)
        before = self.version()
        branch = self.doc.fork()
        try:
            replacement = self._merge_remote(branch, update)
            if replacement is not None:
                branch = replacement
            snapshot = _snapshot(branch, self.root_types)
        except (AssertionError, TypeError, ValueError) as error:
            message = "Loro update contains invalid replicated state"
            raise ReplicationCorruptUpdateError(message) from error
        except BaseException as error:
            if type(error) is BaseException:
                message = "Loro update bytes are corrupt or incompatible"
                raise ReplicationCorruptUpdateError(message) from error
            raise
        return LoroDocumentPrepared(
            None,
            update,
            before,
            branch.oplog_frontiers.encode(),
            (),
            snapshot,
            frozenset(_map_contents(branch.get_value())),
            replacement,
        )

    def _merge_remote(self, branch: LoroDoc, update: bytes) -> LoroDoc | None:
        """Merge into a disposable branch or return a covering checkpoint."""
        try:
            if branch.import_(update).pending is None:
                return None
        except BaseException as error:
            # Loro 1.17 reports missing history on a compacted receiver as
            # an untyped native error instead of returning pending ranges.
            if type(error) is not BaseException or "not included in the shallow history" not in str(error):
                raise

        if not self._retentions and self._is_checkpoint(update):
            checkpoint = self.module.LoroDoc()
            checkpoint.peer_id = self.peer_id
            restored = checkpoint.import_(update)
            if restored.pending is None and checkpoint.oplog_vv.includes_vv(self.doc.oplog_vv):
                return checkpoint
        message = "Loro update needs missing dependencies or a checkpoint covering all local changes"
        raise ReplicationResyncRequiredError(message)

    def export_since(self, version: object | None = None) -> bytes:
        if version is not None and not isinstance(version, bytes):
            message = "Loro version must be encoded frontiers"
            raise TypeError(message)
        try:
            mode = self.module.ExportMode.Snapshot()
            if version is not None:
                vv = self.doc.frontiers_to_vv(self.module.Frontiers.decode(version))
                # Older frontiers can decode to an empty vector even though
                # the missing operations have already been compacted away.
                if vv is not None and vv.includes_vv(self.doc.shallow_since_vv):
                    mode = self.module.ExportMode.Updates(vv)
        except BaseException as error:
            if type(error) is BaseException:
                message = "Loro version is corrupt"
                raise ReplicationCorruptUpdateError(message) from error
            raise
        try:
            update = self.doc.export(mode)
            if isinstance(mode, self.module.ExportMode.Updates) and len(update) > MAX_UPDATE_BYTES:
                update = self.doc.export(self.module.ExportMode.Snapshot())
        except BaseException as error:
            if type(error) is BaseException:
                message = "Loro export state is corrupt"
                raise ReplicationBackendIntegrityError(message) from error
            raise
        if len(update) > self.max_checkpoint_bytes:
            message = "Loro checkpoint exceeds the maximum encoded size; compact history before exporting"
            raise ValueError(message)
        return update

    def change_token(self, prepared: LoroDocumentPrepared) -> object | None:
        if prepared.before == prepared.after:
            return None
        return LoroDocumentToken(
            prepared.before,
            prepared.after,
            prepared.operations,
            self.doc.shallow_since_frontiers.encode(),
            self.backend_version,
        )

    def encode_token(self, token: object) -> bytes:
        if not isinstance(token, LoroDocumentToken):
            message = "Loro token has the wrong backend type"
            raise TypeError(message)
        envelope = _LoroTokenWire(
            schema=1,
            after=base64.b64encode(token.after).decode(),
            before=base64.b64encode(token.before).decode(),
            operations=[_LoroOperationWire.from_operation(operation) for operation in token.operations],
            backend_version=token.backend_version,
            shallow_root=base64.b64encode(token.shallow_root).decode(),
        )
        encoded = json.dumps(
            envelope.model_dump(mode="json", by_alias=True), sort_keys=True, separators=(",", ":")
        ).encode()
        if len(encoded) > MAX_UPDATE_BYTES:
            message = "Loro history token exceeds the maximum encoded size"
            raise ValueError(message)
        return encoded

    def decode_token(self, token: bytes) -> object:
        if len(token) > MAX_UPDATE_BYTES:
            message = "Loro history token exceeds the maximum encoded size"
            raise ValueError(message)
        try:
            envelope = _LoroTokenWire.model_validate_json(token)
        except ValidationError as error:
            message = "Loro token has an unsupported or corrupt schema"
            raise ReplicationCorruptUpdateError(message) from error
        decoded = tuple(operation.to_operation() for operation in envelope.operations)
        try:
            decoded_token = LoroDocumentToken(
                base64.b64decode(envelope.before, validate=True),
                base64.b64decode(envelope.after, validate=True),
                decoded,
                base64.b64decode(envelope.shallow_root, validate=True),
                envelope.backend_version,
            )
        except (ValueError, TypeError) as error:
            message = "Loro token contains corrupt frontier data"
            raise ReplicationCorruptUpdateError(message) from error
        if not _token_operations_valid(decoded_token.operations):
            message = "Loro token contains invalid semantic operations"
            raise ReplicationCorruptUpdateError(message)
        try:
            self.module.Frontiers.decode(decoded_token.before)
            self.module.Frontiers.decode(decoded_token.after)
            self.module.Frontiers.decode(decoded_token.shallow_root)
        except BaseException as error:
            if type(error) is BaseException:
                message = "Loro token contains invalid frontier encodings"
                raise ReplicationCorruptUpdateError(message) from error
            raise
        return decoded_token

    def plan_inverse(self, token: object) -> object | ConflictDetail:
        """Plan selective undo, returning a conflict if history or write ownership has changed.

        Counters and sets use compensating operations. Text uses a filtered native diff;
        other containers check the action's recorded identities before restoring values.
        An unrestricted native diff could overwrite a later register write.
        """
        if not isinstance(token, LoroDocumentToken):
            return ConflictDetail("replicated:loro:token", 0, 0)
        if not _token_operations_valid(token.operations):
            return ConflictDetail("replicated:loro:token", 0, 0)
        if token.backend_version != self.backend_version:
            return ConflictDetail("replicated:loro:backend-version", 0, 0)
        if self._token_is_expired(token):
            return ConflictDetail("replicated:loro:expired", _lineage_from_frontier(token.before), 0)
        index = _UndoIndex(self.doc)
        inverse: list[LoroOperation] = []
        text_paths: set[str] = set()
        for operation in reversed(token.operations):
            data = operation.data
            if operation.kind == "increment":
                amount = data.get("value")
                if isinstance(amount, bool) or not isinstance(amount, int):
                    return ConflictDetail(f"replicated:{operation.path}", 0, 0)
                inverse.append(LoroOperation.create("increment", operation.path, value=-amount))
            elif operation.kind == "add":
                inverse.append(
                    LoroOperation.create("remove", operation.path, value=data["value"], tags=[operation.identity])
                )
            elif operation.kind == "remove":
                inverse.append(
                    LoroOperation.create(
                        "restore",
                        operation.path,
                        value=data["value"],
                        tags=list(data["tags"]),
                        undoes=operation.identity,
                    )
                )
            elif operation.kind == "restore":
                inverse.append(
                    LoroOperation.create("remove", operation.path, value=data["value"], tags=list(data["tags"]))
                )
            elif operation.kind.startswith("text_"):
                text_paths.add(operation.path)
            elif operation.kind == "list_insert":
                conflict = index.conflict(operation, [data["item_id"]], present=True)
                if conflict is not None:
                    return conflict
                inverse.append(LoroOperation.create("list_delete_ids", operation.path, item_ids=[data["item_id"]]))
            elif operation.kind in {"list_delete", "list_delete_ids"}:
                item_ids = [item[0] for item in data["items"]]
                conflict = index.conflict(operation, item_ids, present=False)
                if conflict is not None:
                    return conflict
                inverse.append(
                    LoroOperation.create(
                        "list_restore",
                        operation.path,
                        items=data["items"],
                        before_id=data.get("before_id"),
                        after_id=data.get("after_id"),
                    )
                )
            elif operation.kind == "list_restore":
                conflict = index.conflict(operation, data["item_ids"], present=True)
                if conflict is not None:
                    return conflict
                inverse.append(LoroOperation.create("list_delete_ids", operation.path, item_ids=data["item_ids"]))
            elif operation.kind in {"list_replace", "list_replace_by_id"}:
                conflict = index.conflict(operation, [data["item_id"]], present=True)
                if conflict is not None:
                    return conflict
                inverse.append(
                    LoroOperation.create(
                        "list_replace_by_id",
                        operation.path,
                        item_id=data["item_id"],
                        value=data["previous_value"],
                    )
                )
            elif operation.kind == "movable_insert":
                conflict = index.conflict(operation, [data["item_id"]], present=True)
                if conflict is not None:
                    return conflict
                inverse.append(LoroOperation.create("movable_delete_ids", operation.path, item_ids=[data["item_id"]]))
            elif operation.kind in {"movable_delete", "movable_delete_ids"}:
                conflict = index.conflict(operation, data["item_ids"], present=False)
                if conflict is not None:
                    return conflict
                inverse.append(
                    LoroOperation.create(
                        "movable_restore",
                        operation.path,
                        items=data["items"],
                        before_id=data.get("before_id"),
                        after_id=data.get("after_id"),
                    )
                )
            elif operation.kind == "movable_restore":
                conflict = index.conflict(operation, data["item_ids"], present=True)
                if conflict is not None:
                    return conflict
                inverse.append(LoroOperation.create("movable_delete_ids", operation.path, item_ids=data["item_ids"]))
            elif operation.kind in {"movable_move", "movable_move_between"}:
                conflict = index.conflict(operation, [data["item_id"]], present=True)
                if conflict is not None:
                    return conflict
                inverse.append(
                    LoroOperation.create(
                        "movable_move_between",
                        operation.path,
                        item_id=data["item_id"],
                        before_id=data["previous_before_id"],
                        after_id=data["previous_after_id"],
                    )
                )
            elif operation.kind in {"movable_replace", "movable_replace_by_id"}:
                conflict = index.conflict(operation, [data["item_id"]], present=True)
                if conflict is not None:
                    return conflict
                inverse.append(
                    LoroOperation.create(
                        "movable_replace_by_id",
                        operation.path,
                        item_id=data["item_id"],
                        value=data["previous_value"],
                    )
                )
            elif operation.kind in {"map_set", "map_delete", "map_restore"}:
                root = _root_name("map", operation.path)
                conflict = index.register_conflict(operation, root, index.entries(root).get(data["key"]), data["key"])
                if conflict is not None:
                    return conflict
                inverse.append(
                    LoroOperation.create(
                        "map_restore",
                        operation.path,
                        key=data["key"],
                        present=data["previous_present"],
                        value=data["previous_value"],
                    )
                )
            elif operation.kind in {"tree_create", "tree_restore"}:
                conflict = index.conflict(operation, [data["node_id"]], present=True)
                if conflict is not None:
                    return conflict
                inverse.append(LoroOperation.create("tree_delete", operation.path, node_id=data["node_id"]))
            elif operation.kind in {"tree_move", "tree_move_between"}:
                conflict = index.conflict(operation, [data["node_id"]], present=True)
                if conflict is not None:
                    return conflict
                inverse.append(
                    LoroOperation.create(
                        "tree_move_between",
                        operation.path,
                        node_id=data["node_id"],
                        parent_id=data["previous_parent_id"],
                        index=data["previous_index"],
                    )
                )
            elif operation.kind in {"tree_metadata", "tree_metadata_restore"}:
                root = _root_name("tree", operation.path)
                target = index.tree(operation.path).nodes.get(data["node_id"])
                current = (
                    None
                    if target is None
                    else _map_contents(self.doc.get_tree(root).get_meta(target).get_value()).get(data["key"])
                )
                conflict = index.register_conflict(operation, root, current, f"{data['node_id']}:{data['key']}")
                if conflict is not None:
                    return conflict
                inverse.append(
                    LoroOperation.create(
                        "tree_metadata_restore",
                        operation.path,
                        node_id=data["node_id"],
                        key=data["key"],
                        present=data["previous_present"],
                        value=data["previous_value"],
                    )
                )
            elif operation.kind == "tree_delete":
                conflict = index.conflict(operation, [data["node_id"]], present=False)
                if conflict is not None:
                    return conflict
                index.own_deleted(operation)
                inverse.append(
                    LoroOperation.create(
                        "tree_restore",
                        operation.path,
                        node_id=data["node_id"],
                        subtree=data["subtree"],
                    )
                )
            else:
                return ConflictDetail(f"replicated:{operation.path}", 0, 0)
        try:
            after = self.module.Frontiers.decode(token.after)
            if token.after != self.version():
                edits = [op for op in inverse if op.kind in {"tree_delete", "tree_restore", "tree_move_between"}]
                if edits and (conflict := self._tree_inverse_conflict(edits, after, index)) is not None:
                    return conflict
            text_update = None
            if text_paths:
                reverse = self.doc.diff(after, self.module.Frontiers.decode(token.before))
                filtered = self.module.DiffBatch()
                roots = {_root_name("text", path) for path in text_paths}
                for cid, diff in reverse.get_diff():
                    if isinstance(cid, self.module.ContainerID.Root) and cid.name in roots:
                        filtered.push(cid, diff)
                # The diff addresses positions at the original action's end.
                # Apply it there on a fresh peer, then merge by CRDT identity
                # so intervening insertions cannot shift the deletion target.
                branch = self._fork_at(after)
                branch.set_detached_editing(True)
                base = branch.oplog_vv
                branch.apply_diff(filtered)
                branch.commit()
                text_update = branch.export(self.module.ExportMode.Updates(base))
        except BaseException as error:
            if type(error) is BaseException:
                return ConflictDetail("replicated:loro:expired", _lineage_from_frontier(token.before), 0)
            raise
        return LoroDocumentInverse(tuple(inverse), text_update, tuple(sorted(text_paths)))

    def _fork_at(self, frontier: Frontiers) -> LoroDoc:
        # Loro cannot fork_at on shallow documents. Checking out a retained
        # frontier on an isolated fork works across compaction.
        branch = self.doc.fork()
        branch.checkout(frontier)
        return branch

    def _tree_inverse_conflict(
        self, edits: list[LoroOperation], after: Frontiers, index: _UndoIndex
    ) -> ConflictDetail | None:
        # A parent retains its move authority when a peer changes its metadata
        # or adds a child. Undoing its creation would silently delete those edits.
        original = None
        preview = self.branch()
        expected = _lineage_from_frontier(after.encode())
        actual = _lineage_from_frontier(preview.base)
        for edit in edits:
            path = edit.path
            node_id = edit.data["node_id"]
            root = _root_name("tree", path)
            conflict = ConflictDetail(f"replicated:{path}:{node_id}", expected, actual)
            if edit.kind == "tree_delete":
                if original is None:
                    original = self._fork_at(after)
                previous = _LogicalTree(original.get_tree(root))
                current = index.tree(path)
                if node_id not in current.nodes:
                    # This action also deleted the node, so an earlier inverse must have restored it.
                    if node_id not in _LogicalTree(preview.doc.get_tree(root)).nodes:
                        return conflict
                elif (
                    node_id not in previous.nodes
                    or previous.nodes[node_id] != current.nodes[node_id]
                    # Siblings outside the subtree may have changed its position.
                    or previous.subtree(node_id, 0) != current.subtree(node_id, 0)
                ):
                    return conflict
            # A restore or move can depend on a parent restored by an earlier
            # inverse. Resolve those references in order on a disposable branch.
            try:
                preview.apply(edit)
            except ValueError:
                return conflict
        return None

    def encode_prepared(self, prepared: LoroDocumentPrepared) -> bytes:
        return prepared.update

    def retain_token(self, token: object) -> object:
        if not isinstance(token, LoroDocumentToken) or self._token_is_expired(token):
            message = "cannot retain an expired or foreign Loro token"
            raise ValueError(message)
        retention = uuid.uuid7()
        self._retentions[retention] = token.before
        return retention

    def release_token(self, retention: object) -> None:
        if isinstance(retention, uuid.UUID):
            self._retentions.pop(retention, None)

    def compact(self) -> None:
        """Replace the native document with a shallow snapshot preserving leased history.

        The intersection of retained before-versions bounds compaction. Without leases,
        older inverse tokens may expire; current visible state is preserved.
        """
        target = self.doc.oplog_vv
        for encoded in self._retentions.values():
            frontiers = self.module.Frontiers.decode(encoded)
            retained = self.doc.frontiers_to_vv(frontiers)
            if retained is None:
                message = "a retained Loro token no longer has available history"
                raise ReplicationBackendIntegrityError(message)
            target = target.intersection(retained)
        # Version vectors include superseded peer heads. Only the causal
        # frontier should constrain the history that survives compaction.
        frontiers = self.doc.vv_to_frontiers(target)
        try:
            snapshot = self.doc.export(self.module.ExportMode.ShallowSnapshot(frontiers))
            compacted = self.module.LoroDoc()
            compacted.peer_id = self.peer_id
            compacted.import_(snapshot)
        except BaseException as error:
            if type(error) is BaseException:
                message = "Loro failed to compact at the retained history boundary"
                raise ReplicationBackendIntegrityError(message) from error
            raise
        self.doc = compacted

    def _token_is_expired(self, token: LoroDocumentToken) -> bool:
        try:
            token_before = self.module.Frontiers.decode(token.before)
            before_vv = self.doc.frontiers_to_vv(token_before)
            after_vv = self.doc.frontiers_to_vv(self.module.Frontiers.decode(token.after))
        except BaseException as error:
            if type(error) is BaseException:
                return True
            raise
        # A document can include the starting frontier without having
        # received the action itself, especially on the first write.
        return (
            before_vv is None
            or after_vv is None
            or not self.doc.oplog_vv.includes_vv(after_vv)
            or not after_vv.includes_vv(before_vv)
            or not before_vv.includes_vv(self.doc.shallow_since_vv)
        )
