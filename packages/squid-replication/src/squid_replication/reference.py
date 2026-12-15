"""Deterministic operation-log backend for counter and tagged-set conformance tests."""

import json
from collections.abc import Collection, Iterable, Iterator
from dataclasses import dataclass
from typing import Any, Literal, TypeGuard, cast

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from squid_reactivity.transactions import ConflictDetail
from squid_replication.model import ReplicatedSnapshot
from squid_replication.transport import MAX_UPDATE_BYTES

_MAX_OPERATIONS = 10_000


@dataclass(frozen=True, slots=True, order=True)
class OperationId:
    replica: str
    sequence: int

    def encode(self) -> str:
        return f"{self.replica}:{self.sequence}"

    @classmethod
    def decode(cls, value: str) -> OperationId:
        replica, sequence = value.rsplit(":", 1)
        identity = cls(replica, int(sequence))
        if identity.sequence < 1 or identity.encode() != value:
            message = "replicated operation IDs require a positive decimal sequence"
            raise ValueError(message)
        return identity


@dataclass(frozen=True, slots=True)
class ReferenceOperation:
    identity: OperationId
    kind: str
    path: str
    value: str | int
    tags: tuple[OperationId, ...] = ()
    undoes: OperationId | None = None
    """The removal a ``restore`` reverses. Set on that kind alone."""


class _OperationWire(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    id: str
    kind: Literal["increment", "add", "remove", "restore"]
    path: str
    value: int | str
    tags: list[str]
    undoes: str | None

    @field_validator("id", "undoes")
    @classmethod
    def valid_id(cls, value: str | None) -> str | None:
        if value is not None:
            OperationId.decode(value)
        return value

    @field_validator("tags")
    @classmethod
    def valid_tags(cls, values: list[str]) -> list[str]:
        for value in values:
            OperationId.decode(value)
        return values

    @model_validator(mode="after")
    def matching_kind(self) -> _OperationWire:
        if (self.kind == "increment" and not isinstance(self.value, int)) or (
            self.kind != "increment" and not isinstance(self.value, str)
        ):
            message = "replicated operation value does not match its kind"
            raise ValueError(message)
        removes = self.kind in {"remove", "restore"}
        if bool(self.tags) != removes or len(set(self.tags)) != len(self.tags):
            message = "only removals and restores carry a nonempty list of unique add tags"
            raise ValueError(message)
        # Only a restore can name the removal it reverses; this prevents a different
        # operation kind from cancelling an otherwise unrelated removal.
        if (self.kind == "restore") != (self.undoes is not None):
            message = "replicated operation names a reversed removal it does not match"
            raise ValueError(message)
        return self

    def to_operation(self) -> ReferenceOperation:
        return ReferenceOperation(
            OperationId.decode(self.id),
            self.kind,
            self.path,
            self.value,
            tuple(OperationId.decode(tag) for tag in self.tags),
            None if self.undoes is None else OperationId.decode(self.undoes),
        )

    @classmethod
    def from_operation(cls, operation: ReferenceOperation) -> _OperationWire:
        return cls(
            id=operation.identity.encode(),
            kind=cast(Literal["increment", "add", "remove", "restore"], operation.kind),
            path=operation.path,
            value=operation.value,
            tags=[tag.encode() for tag in operation.tags],
            undoes=None if operation.undoes is None else operation.undoes.encode(),
        )


class _EnvelopeWire(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    backend: Literal["squid-reference-v1"]
    version: int = Field(alias="schema", strict=True, ge=1, le=1)
    kind: Literal["update", "history-token"]
    operations: list[_OperationWire] = Field(max_length=_MAX_OPERATIONS)


@dataclass(frozen=True, slots=True)
class ReferenceVersion:
    operations: frozenset[OperationId]


@dataclass(frozen=True, slots=True)
class PreparedReferenceUpdate:
    base: ReferenceVersion | None
    operations: tuple[ReferenceOperation, ...]


def _live_additions(operations: Collection[ReferenceOperation]) -> Iterator[ReferenceOperation]:
    # A removal can arrive before its add. Match the set and value as well
    # as the tag so a mismatched reference cannot hide an unrelated add.
    cancelled = {(op.undoes, op.path, op.value, op.tags) for op in operations if op.kind == "restore"}
    removed = {
        (tag, op.path, op.value)
        for op in operations
        if op.kind == "remove" and (op.identity, op.path, op.value, op.tags) not in cancelled
        for tag in op.tags
    }
    for op in operations:
        if op.kind == "add" and (op.identity, op.path, op.value) not in removed:
            yield op


def _snapshot(operations: Collection[ReferenceOperation]) -> ReplicatedSnapshot:
    counters: dict[str, int] = {}
    sets: dict[str, set[str]] = {}
    for operation in operations:
        if operation.kind == "increment":
            assert isinstance(operation.value, int)
            counters[operation.path] = counters.get(operation.path, 0) + operation.value
    for addition in _live_additions(operations):
        assert isinstance(addition.value, str)
        sets.setdefault(addition.path, set()).add(addition.value)
    return ReplicatedSnapshot(counters=counters, sets=sets)


class ReferenceBranch:
    def __init__(self, engine: ReferenceEngine) -> None:
        self._engine = engine
        self._base = engine.version()
        self._operations: list[ReferenceOperation] = []

    @property
    def base(self) -> ReferenceVersion:
        return self._base

    def _view(self) -> Collection[ReferenceOperation]:
        # The log is append-only. A later import invalidates this branch at
        # prepare, but must not change its reads before that check.
        view = {key: self._engine._operations[key] for key in self._base.operations}
        view.update((op.identity, op) for op in self._operations)
        return view.values()

    def stage(self, kind: str, path: str, **data: Any) -> None:
        value = data["value"]
        if kind == "discard":
            tags = tuple(
                sorted(op.identity for op in _live_additions(self._view()) if op.path == path and op.value == value)
            )
            if tags:
                self._operations.append(self._engine.operation("remove", path, value, tags))
        else:
            self._operations.append(self._engine.operation(kind, path, value))

    def snapshot(self) -> ReplicatedSnapshot:
        return _snapshot(self._view())

    def prepare(self, base: object) -> PreparedReferenceUpdate:
        assert isinstance(base, ReferenceVersion)
        return PreparedReferenceUpdate(base, tuple(self._operations))

    def stage_inverse(self, inverse: object) -> None:
        if not isinstance(inverse, tuple) or not all(isinstance(item, ReferenceOperation) for item in inverse):
            message = "reference inverse has the wrong backend type"
            raise TypeError(message)
        self._operations.extend(inverse)


class ReferenceEngine:
    """A deterministic counter and observed-remove set backend for conformance tests.

    Operations merge by identity; replay is idempotent, but reusing an identity with
    different content is rejected. The log is retained indefinitely and is intended
    for small tests and examples, not bounded production storage.
    """

    backend_id = "squid-reference-v1"
    container_kinds = frozenset({"counter", "set"})
    max_checkpoint_bytes = MAX_UPDATE_BYTES

    def __init__(self, replica_id: str) -> None:
        # Operation IDs and the transport envelope must format string subclasses identically.
        self.replica_id = str.__str__(replica_id)
        self._next_sequence = 0
        self._operations: dict[OperationId, ReferenceOperation] = {}
        self._retentions: set[object] = set()

    def operation(
        self,
        kind: str,
        path: str,
        value: str | int,
        tags: tuple[OperationId, ...] = (),
        undoes: OperationId | None = None,
    ) -> ReferenceOperation:
        self._next_sequence += 1
        return ReferenceOperation(OperationId(self.replica_id, self._next_sequence), kind, path, value, tags, undoes)

    def version(self) -> ReferenceVersion:
        return ReferenceVersion(frozenset(self._operations))

    def branch(self) -> ReferenceBranch:
        return ReferenceBranch(self)

    def snapshot(self) -> ReplicatedSnapshot:
        return _snapshot(self._operations.values())

    def _checked_operations(
        self, operations: Iterable[ReferenceOperation], *, history: bool = False
    ) -> tuple[ReferenceOperation, ...]:
        """Coalesce replayed updates, rejecting conflicts before anything is applied."""
        batch: dict[OperationId, ReferenceOperation] = {}
        for operation in operations:
            identity = operation.identity
            if history and identity in batch:
                # A repeated increment in a token would apply its inverse twice.
                message = f"replicated history token repeats operation {identity.encode()!r}"
                raise ValueError(message)
            existing = batch.get(identity) or self._operations.get(identity)
            if existing is not None and existing != operation:
                message = f"replicated operation identity {identity.encode()!r} was reused"
                raise ValueError(message)
            batch[identity] = operation
        return tuple(batch.values())

    def apply(self, prepared: PreparedReferenceUpdate) -> None:
        for operation in self._checked_operations(prepared.operations):
            self._operations.setdefault(operation.identity, operation)
            if operation.identity.replica == self.replica_id:
                # A restarted replica must advance past its old IDs; reusing one would make
                # peers mistake new work for an already-seen operation.
                self._next_sequence = max(self._next_sequence, operation.identity.sequence)

    def prepare_remote(self, update: bytes) -> PreparedReferenceUpdate:
        operations = self._decode_envelope(update, kind="update")
        novel = tuple(operation for operation in operations if self._operations.get(operation.identity) != operation)
        return PreparedReferenceUpdate(None, novel)

    def encode_token(self, token: object) -> bytes:
        """Encode one action's opaque change token for durable history tests."""
        if not isinstance(token, tuple) or not all(isinstance(item, ReferenceOperation) for item in token):
            message = "reference token has the wrong backend type"
            raise TypeError(message)
        return self._encode_envelope("history-token", token)

    def change_token(self, prepared: PreparedReferenceUpdate) -> object | None:
        return prepared.operations or None

    def decode_token(self, token: bytes) -> tuple[ReferenceOperation, ...]:
        """Decode a schema-checked action token without applying it."""
        return self._decode_envelope(token, kind="history-token")

    def _owns_token(self, token: object) -> TypeGuard[tuple[ReferenceOperation, ...]]:
        return (
            isinstance(token, tuple)
            and bool(token)
            and all(isinstance(op, ReferenceOperation) and self._operations.get(op.identity) == op for op in token)
            and len({op.identity for op in token}) == len(token)
        )

    def plan_inverse(self, token: object) -> object | ConflictDetail:
        if not self._owns_token(token):
            return ConflictDetail("replicated:reference:token", 0, 0)
        inverse: list[ReferenceOperation] = []
        for operation in reversed(token):
            if operation.kind == "increment":
                assert isinstance(operation.value, int)
                inverse.append(self.operation("increment", operation.path, -operation.value))
            elif operation.kind == "add":
                inverse.append(self.operation("remove", operation.path, operation.value, (operation.identity,)))
            elif operation.kind == "remove":
                inverse.append(
                    self.operation("restore", operation.path, operation.value, operation.tags, operation.identity)
                )
            elif operation.kind == "restore":
                inverse.append(self.operation("remove", operation.path, operation.value, operation.tags))
            else:
                return ConflictDetail(f"replicated:{operation.path}", 0, 0)
        return tuple(inverse)

    def encode_prepared(self, prepared: PreparedReferenceUpdate) -> bytes:
        return self.encode_update(prepared.operations)

    def retain_token(self, token: object) -> object:
        if not self._owns_token(token):
            message = "cannot retain a reference action absent from this document"
            raise ValueError(message)
        retention = object()
        self._retentions.add(retention)
        return retention

    def release_token(self, retention: object) -> None:
        self._retentions.discard(retention)

    def compact(self) -> None:
        """Keep the entire reference log; this test backend does not compact history."""

    def export_since(self, version: object | None = None) -> bytes:
        known = version.operations if isinstance(version, ReferenceVersion) else frozenset()
        operations = tuple(
            operation for identity, operation in sorted(self._operations.items()) if identity not in known
        )
        return self._encode_envelope("update", operations)

    def encode_update(self, operations: tuple[ReferenceOperation, ...]) -> bytes:
        """Encode exactly one committed participant change for outbound transport."""
        return self._encode_envelope("update", operations)

    def _decode_envelope(self, data: bytes, *, kind: str) -> tuple[ReferenceOperation, ...]:
        if len(data) > MAX_UPDATE_BYTES:
            message = "replicated update exceeds the maximum encoded size"
            raise ValueError(message)
        try:
            envelope = _EnvelopeWire.model_validate_json(data)
        except ValidationError as error:
            message = "replicated update has invalid fields or schema"
            raise ValueError(message) from error
        if envelope.kind != kind:
            message = "replicated update has the wrong backend or schema"
            raise ValueError(message)
        return self._checked_operations(
            (item.to_operation() for item in envelope.operations), history=kind == "history-token"
        )

    def _encode_envelope(
        self, kind: Literal["update", "history-token"], operations: tuple[ReferenceOperation, ...]
    ) -> bytes:
        envelope = _EnvelopeWire(
            schema=1,
            backend=cast(Literal["squid-reference-v1"], self.backend_id),
            kind=kind,
            operations=[_OperationWire.from_operation(operation) for operation in operations],
        )
        encoded = json.dumps(
            envelope.model_dump(mode="json", by_alias=True), sort_keys=True, separators=(",", ":")
        ).encode()
        if len(encoded) > MAX_UPDATE_BYTES:
            message = "replicated update exceeds the maximum encoded size"
            raise ValueError(message)
        return encoded


@dataclass(frozen=True, slots=True)
class ReferenceBackend:
    """Create deterministic engines for small conformance tests and examples."""

    backend_id = ReferenceEngine.backend_id

    def open_engine(self, replica_id: str, document_id: str) -> ReferenceEngine:
        return ReferenceEngine(replica_id)
