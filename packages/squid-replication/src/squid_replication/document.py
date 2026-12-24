"""Reactive replicated documents integrated as Squid action participants."""

import base64
import binascii
import json
import weakref
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from typing import Any, override

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from squid_reactivity import ReactiveConflictError
from squid_reactivity.transactions import (
    ActorRef,
    CausalRef,
    ConflictDetail,
    HistoryLease,
    Origin,
    RetainsHistory,
    TransactionContext,
    TransactionContribution,
    TransactionPurpose,
    TransactionView,
    VersionSource,
    enlist,
    transaction,
    transaction_participant,
)
from squid_replication.containers import (
    ReplicatedCounter,
    ReplicatedList,
    ReplicatedMap,
    ReplicatedMovableList,
    ReplicatedSet,
    ReplicatedText,
    ReplicatedTree,
)
from squid_replication.engine import ReplicaBranch, ReplicationBackend, ReplicationEngine
from squid_replication.model import ReplicatedSnapshot
from squid_replication.transport import ReplicationUpdate

_DEDUP_LIMIT = 10_000
_PENDING_UPDATE_LIMIT = 1_000


class _HistoryTokenEnvelope(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    backend: str
    document: str
    payload: str
    version: int = Field(alias="schema", strict=True, ge=1, le=1)
    token_epoch: int = Field(ge=0, strict=True)


class ReplicationError(Exception):
    """Base for replication lifecycle and backend errors.

    Subclasses also inherit a standard exception type. Validation can raise standard
    ValueError, TypeError, or RuntimeError directly.
    """


class ReplicaClosedError(ReplicationError, RuntimeError):
    """A replicated scope or document has been closed and no longer grants mutation authority."""


class ReplicationResyncRequiredError(ReplicationError, RuntimeError):
    """The receiver needs earlier changes or the sender's outbound queue overflowed.

    Export from the receiver's version or deliver a full checkpoint.
    """


class ReplicationCorruptUpdateError(ReplicationError, ValueError):
    """A backend update or durable token failed structural or native decoding."""


class ReplicationBackendIntegrityError(ReplicationError, RuntimeError):
    """A validated backend operation failed at the canonical apply boundary."""


class UnsupportedReplicationContainerError(ReplicationError, TypeError):
    """The explicitly selected backend does not implement a requested container class."""


@dataclass(frozen=True, slots=True, eq=False)
class ReplicationResync:
    """A transport envelope and its local outbound position. Send only payload to the peer."""

    payload: bytes
    _document: weakref.ReferenceType[ReplicatedDocument]
    _sequence: int


@dataclass(frozen=True, slots=True)
class PreparedReplicationInverse:
    """An opaque semantic inverse for one token at one committed version."""

    payload: object
    token: ReplicationChangeToken
    version: object
    history_revision: int


@dataclass(frozen=True, slots=True)
class ReplicationChangeToken(RetainsHistory):
    """An action-addressable semantic token retained by opted-in history."""

    document: weakref.ReferenceType[ReplicatedDocument]
    backend_token: object
    token_epoch: int

    def encode(self) -> bytes:
        """Encode this token for durable history while its document remains available."""
        document = self.document()
        if document is None or document.closed:
            message = "replicated history token no longer has a live document"
            raise ReplicaClosedError(message)
        envelope = _HistoryTokenEnvelope(
            schema=1,
            backend=document.engine.backend_id,
            document=document.document_id,
            payload=base64.b64encode(document.engine.encode_token(self.backend_token)).decode("ascii"),
            token_epoch=self.token_epoch,
        )
        return json.dumps(
            envelope.model_dump(mode="json", by_alias=True), sort_keys=True, separators=(",", ":")
        ).encode()

    @classmethod
    def decode(cls, document: ReplicatedDocument, token: bytes) -> ReplicationChangeToken:
        """Reload an encoded token against the current instance of its document."""
        document._ensure_open()
        try:
            envelope = _HistoryTokenEnvelope.model_validate_json(token, strict=True)
        except ValidationError as error:
            message = "replicated history token has an unsupported or corrupt schema"
            raise ValueError(message) from error
        if envelope.backend != document.engine.backend_id or envelope.document != document.document_id:
            message = "replicated history token targets the wrong backend or document"
            raise ValueError(message)
        try:
            backend_token = document.engine.decode_token(base64.b64decode(envelope.payload, validate=True))
        except (binascii.Error, TypeError, ValueError) as error:
            message = "replicated history token has corrupt backend data"
            raise ValueError(message) from error
        return cls(weakref.ref(document), backend_token, envelope.token_epoch)

    def plan_inverse(self) -> PreparedReplicationInverse | ConflictDetail:
        """Plan an inverse against current state, returning a conflict if it cannot be applied.

        Closed documents, expired token generations, and backend conflicts leave state
        unchanged. Planning does not stage the inverse; use stage_inverse in a transaction.
        """
        document = self.document()
        if document is None or document.closed:
            return ConflictDetail("replicated:closed", 0, 0)
        if self.token_epoch != document.token_epoch:
            return ConflictDetail(f"replicated:{document.document_id}:expired", self.token_epoch, document.token_epoch)
        inverse = document.engine.plan_inverse(self.backend_token)
        if isinstance(inverse, ConflictDetail):
            return inverse
        return PreparedReplicationInverse(inverse, self, document.version(), document._history_revision)

    def stage_inverse(self, inverse: PreparedReplicationInverse) -> None:
        """Stage this token's inverse before other edits to the same document."""
        document = self.document()
        if document is None or document.closed:
            detail = ConflictDetail("replicated:closed", 0, 0)
            raise ReactiveConflictError(detail, "replicated document is no longer available")
        if inverse.token is not self:
            detail = ConflictDetail(document.identity, id(inverse.token), id(self))
            raise ReactiveConflictError(detail, "replicated inverse belongs to another change")
        document._check_history(inverse.history_revision)
        current = document.version()
        if current != inverse.version or transaction_participant(document) is not None:
            detail = ConflictDetail(document.identity, hash(inverse.version), hash(current))
            raise ReactiveConflictError(detail, "replicated document changed after inverse planning")
        document._edit(lambda branch: branch.stage_inverse(inverse.payload), history_revision=inverse.history_revision)

    @override
    def retain(self) -> ReplicationHistoryLease:
        """Retain the backend history needed by this token until the returned lease releases it."""
        document = self.document()
        if document is None or document.closed:
            message = "replicated history token no longer has a live document"
            raise ReplicaClosedError(message)
        if self.token_epoch != document.token_epoch:
            message = "cannot retain an expired replicated history token"
            raise ValueError(message)
        retention = document.engine.retain_token(self.backend_token)
        return ReplicationHistoryLease(weakref.ref(document), retention)


@dataclass(slots=True)
class ReplicationHistoryLease(HistoryLease):
    """Retain inverse metadata until :meth:`release` is called or this lease is collected."""

    document: weakref.ReferenceType[ReplicatedDocument]
    retention: object | None

    @override
    def release(self) -> None:
        """Release this token's compaction boundary; repeated calls do nothing."""
        retention = self.retention
        if retention is None:
            return
        self.retention = None
        document = self.document()
        if document is not None:
            document.engine.release_token(retention)

    def __del__(self) -> None:
        self.release()


@dataclass(frozen=True, slots=True)
class _PreparedChange:
    backend: object
    token: ReplicationChangeToken
    outbound: ReplicationUpdate | None


class _ReplicationParticipant:
    def __init__(
        self,
        document: ReplicatedDocument,
        *,
        history_revision: int | None = None,
        remote_payload: bytes | None = None,
        remote_update_id: str | None = None,
    ) -> None:
        self.document = document
        self.branch = document.engine.branch() if remote_payload is None else None
        self.staged_snapshot: ReplicatedSnapshot | None = None
        self.history_revision = history_revision
        self.remote_payload = remote_payload
        self.remote_update_id = remote_update_id

    def prepare(self, view: TransactionView) -> _PreparedChange | None:
        document = self.document
        document._ensure_open()
        if self.history_revision is not None:
            document._check_history(self.history_revision)
        engine = document.engine
        if self.remote_payload is not None:
            prepared = engine.prepare_remote(self.remote_payload)
        else:
            assert self.branch is not None
            base = self.branch.base
            current = engine.version()
            if current != base:
                detail = ConflictDetail(document.identity, hash(base), hash(current))
                raise ReactiveConflictError(detail, f"{document.identity} changed before replicated prepare")
            prepared = self.branch.prepare(base)

        backend_token = engine.change_token(prepared)
        if backend_token is None:
            return None
        token = ReplicationChangeToken(weakref.ref(document), backend_token, document.token_epoch)
        outbound = None
        if self.remote_payload is None:
            # Serialization can fail. Reject the entire edit before any participant publishes.
            outbound = ReplicationUpdate.create(
                document_id=document.document_id,
                backend_id=engine.backend_id,
                source_replica_id=engine.replica_id,
                payload=engine.encode_prepared(prepared),
                origin_transaction_id=view.context.transaction_id,
            )
            outbound.encode()
        return _PreparedChange(prepared, token, outbound)

    def describe_change(self, prepared: _PreparedChange | None) -> TransactionContribution | None:
        return None if prepared is None else TransactionContribution(self.document.identity, prepared.token)

    def apply(self, prepared: _PreparedChange | None) -> None:
        if prepared is not None:
            self.document._snapshot = self.document.engine.apply(prepared.backend)
            self.document._advance_version()
            if prepared.outbound is not None:
                self.document._queue_update(prepared.outbound)
        # A nested import can still roll back until the outer transaction commits.
        if self.remote_update_id is not None:
            self.document._remember_update(self.remote_update_id)

    def abort(self, prepared: _PreparedChange | None, cause: BaseException) -> None:
        return None

    def finalize(self, prepared: _PreparedChange | None) -> None:
        if self.document.closed or prepared is None:
            return
        self.document._notify()


class ReplicatedDocument(VersionSource):
    """Expose transaction-aware snapshots and mutations for one replicated document.

    Container mutations require a Squid transaction and are staged on an isolated
    branch. Reads inside that transaction see staged work; other reads see committed
    state. Remote imports enter through the same transaction machinery. The host
    transports local updates through subscriptions or the bounded drain buffer.

    Close rejects future reads, mutations, imports, and subscriptions and clears local
    listeners and buffers. It does not erase backend data.
    """

    def __init__(self, document_id: str, engine: ReplicationEngine[Any]) -> None:
        super().__init__()
        self.document_id = str.__str__(document_id)
        ReplicationUpdate.validate_route(
            document_id=self.document_id, backend_id=engine.backend_id, source_replica_id=engine.replica_id
        )
        self.engine = engine
        self._owner: weakref.ReferenceType[Replica] | None = None
        self.closed = False
        self._snapshot: ReplicatedSnapshot | None = None
        self._listeners: dict[object, Callable[[ReplicatedSnapshot], None]] = {}
        self._update_listeners: dict[object, Callable[[ReplicationUpdate], None]] = {}
        self._notifications: deque[Callable[[], None]] = deque()
        self._notifying = False
        self._pending_updates: deque[ReplicationUpdate] = deque(maxlen=_PENDING_UPDATE_LIMIT)
        self._seen_updates: deque[str] = deque(maxlen=_DEDUP_LIMIT)
        self._seen_update_ids: set[str] = set()
        self._token_epoch = 0
        self._history_revision = 0
        self._outbound_sequence = 0
        self._acknowledged_sequence = 0

    @property
    def identity(self) -> str:
        return f"replicated:{self.document_id}"

    @property
    def token_epoch(self) -> int:
        """Return the local backend-history generation used by retained inverse tokens."""
        return self._token_epoch

    @property
    def pending_update_count(self) -> int:
        """Return the bounded number of committed envelopes awaiting host transport."""
        return len(self._pending_updates)

    @property
    def resync_required(self) -> bool:
        """Whether outbound overflow has left the pending buffer unable to carry a peer forward."""
        return self.dropped_update_count > 0

    @property
    def dropped_update_count(self) -> int:
        """Return how many outbound updates overflow discarded since the last acknowledged resync."""
        return self._outbound_sequence - self._acknowledged_sequence - len(self._pending_updates)

    @property
    def subscription_count(self) -> int:
        """Return the snapshot and outbound listener authorities owned by this document."""
        return len(self._listeners) + len(self._update_listeners)

    @property
    def deduplication_count(self) -> int:
        """Return the bounded number of remote update identities retained for deduplication."""
        return len(self._seen_update_ids)

    def snapshot(self) -> ReplicatedSnapshot:
        """Return the staged snapshot inside an editing transaction, otherwise committed state."""
        self._ensure_open()
        self._track_version()
        participant = transaction_participant(self)
        if isinstance(participant, _ReplicationParticipant) and participant.branch is not None:
            if participant.staged_snapshot is None:
                participant.staged_snapshot = participant.branch.snapshot()
            return participant.staged_snapshot
        if self._snapshot is None:
            self._snapshot = self.engine.snapshot()
        return self._snapshot

    def counter(self, path: str) -> ReplicatedCounter:
        self._require_container("counter")
        return ReplicatedCounter(self, path)

    def set(self, path: str) -> ReplicatedSet:
        self._require_container("set")
        return ReplicatedSet(self, path)

    def text(self, path: str) -> ReplicatedText:
        self._require_container("text")
        return ReplicatedText(self, path)

    def list(self, path: str) -> ReplicatedList:
        self._require_container("list")
        return ReplicatedList(self, path)

    def movable_list(self, path: str) -> ReplicatedMovableList:
        self._require_container("movable")
        return ReplicatedMovableList(self, path)

    def map(self, path: str) -> ReplicatedMap:
        self._require_container("map")
        return ReplicatedMap(self, path)

    def tree(self, path: str) -> ReplicatedTree:
        self._require_container("tree")
        return ReplicatedTree(self, path)

    def export_since(self, version: object | None = None) -> bytes:
        """Encode a transport envelope containing backend changes since version.

        None requests a full checkpoint. Versions are backend-opaque and may become
        unavailable after compaction; exporting does not drain queued local updates.
        """
        self._ensure_open()
        update = ReplicationUpdate.create(
            document_id=self.document_id,
            backend_id=self.engine.backend_id,
            source_replica_id=self.engine.replica_id,
            payload=self.engine.export_since(version),
            origin_transaction_id=None,
        )
        return update.encode()

    def version(self) -> object:
        """Return the backend-opaque version a peer can pass back to :meth:`export_since`."""
        self._ensure_open()
        return self.engine.version()

    def import_update(self, update: bytes) -> None:
        """Validate routing and apply a remote envelope through a reactive transaction.

        Recently seen update IDs are ignored. Imports that change backend state notify
        snapshot listeners but are not republished as local outbound updates.
        If prerequisites are missing, ReplicationResyncRequiredError leaves the
        envelope retryable. Deliver the missing changes before retrying.

        Call outside an active transaction to give the import its own remote action
        context. A nested import joins its caller's transaction and must be the
        only distinct update to this document in that transaction.
        """
        self._ensure_open()
        envelope = ReplicationUpdate.decode(update, max_checkpoint_bytes=self.engine.max_checkpoint_bytes)
        if envelope.document_id != self.document_id:
            message = f"replicated update targets {envelope.document_id!r}, not {self.document_id!r}"
            raise ValueError(message)
        if envelope.backend_id != self.engine.backend_id:
            message = f"replicated update uses backend {envelope.backend_id!r}, not {self.engine.backend_id!r}"
            raise ValueError(message)
        update_id = str(envelope.update_id)
        if update_id in self._seen_update_ids:
            return
        cause = (
            None
            if envelope.origin_transaction_id is None
            else CausalRef("remote_action", str(envelope.origin_transaction_id))
        )
        context = TransactionContext.create(
            f"Import {self.document_id}",
            kind=TransactionPurpose.REMOTE,
            origin=Origin(cause, envelope.origin_transaction_id),
            actor=ActorRef("replica", envelope.source_replica_id),
            metadata={"document_id": self.document_id, "update_id": update_id},
        )
        with transaction(transaction_context=context):
            joined = enlist(
                self,
                lambda: _ReplicationParticipant(self, remote_payload=envelope.payload, remote_update_id=update_id),
            )
            assert joined is not None
            if joined.remote_update_id != update_id:
                message = "a remote import cannot share a document with another update in one transaction"
                raise RuntimeError(message)

    def subscribe(self, callback: Callable[[ReplicatedSnapshot], None]) -> Callable[[], None]:
        """Receive snapshots after committed backend changes, without an initial callback.

        The returned function unsubscribes; closing the document also clears the listener.
        """
        self._ensure_open()
        token = object()
        self._listeners[token] = callback

        def unsubscribe() -> None:
            self._listeners.pop(token, None)

        return unsubscribe

    def subscribe_updates(self, callback: Callable[[ReplicationUpdate], None]) -> Callable[[], None]:
        """Receive local update envelopes synchronously after commit, without replaying older updates.

        Delivery is independent of the drain buffer. Callbacks should hand off transport work
        without raising; the document does not retry callbacks or await delivery. The returned
        function unsubscribes, and closing the document clears all listeners.
        """
        self._ensure_open()
        token = object()
        self._update_listeners[token] = callback

        def unsubscribe() -> None:
            self._update_listeners.pop(token, None)

        return unsubscribe

    def drain_updates(self) -> tuple[ReplicationUpdate, ...]:
        """Take and clear retained local updates for an application-owned transport.

        On ReplicationResyncRequiredError, call prepare_resync with the peer's version
        or request a full checkpoint. Acknowledge the export after delivery.
        """
        self._ensure_open()
        if self.resync_required:
            message = (
                f"replicated document {self.document_id!r} dropped {self.dropped_update_count} outbound "
                "updates; export from the peer's version and acknowledge the resync"
            )
            raise ReplicationResyncRequiredError(message)
        updates = tuple(self._pending_updates)
        self._pending_updates.clear()
        self._acknowledged_sequence = self._outbound_sequence
        return updates

    def prepare_resync(self, version: object | None = None) -> ReplicationResync:
        """Capture a peer update and the position it covers in this document's outbound buffer.

        Pass a peer version for an incremental export, or omit it for a full checkpoint.
        Send the payload and keep the result locally until delivery succeeds.
        """
        sequence = self._outbound_sequence
        return ReplicationResync(self.export_since(version), weakref.ref(self), sequence)

    def acknowledge_resync(self, resync: ReplicationResync) -> None:
        """Retire updates covered by a delivered export. Repeated acknowledgments are harmless.

        Later updates stay queued. If any of those have already overflowed, draining
        still requires a newer export. The receipt belongs to the document that issued it.
        """
        self._ensure_open()
        if resync._document() is not self:
            message = "resync belongs to a different document"
            raise ValueError(message)
        if resync._sequence <= self._acknowledged_sequence:
            return
        remaining = self._outbound_sequence - resync._sequence
        while len(self._pending_updates) > remaining:
            self._pending_updates.popleft()
        self._acknowledged_sequence = resync._sequence

    def compact_history(self) -> None:
        """Compact backend history without crossing any retained token lease."""
        self._ensure_open()
        if isinstance(transaction_participant(self), _ReplicationParticipant):
            message = "replicated history cannot be compacted inside a transaction that edits the document"
            raise TypeError(message)
        self.engine.compact()
        # Leased tokens survive, but staged native updates need a fresh plan.
        self._history_revision += 1
        self._snapshot = None

    def checkpoint(self) -> bytes:
        """Export current backend state in a transport envelope.

        The envelope has a payload checksum; authentication is the host's responsibility.
        """
        return self.export_since()

    def expire_history_tokens(self) -> None:
        """Expire retained inverse authority before backend compaction discards its metadata."""
        self._ensure_open()
        self._token_epoch += 1
        self._history_revision += 1

    def _check_history(self, expected: int) -> None:
        if expected != self._history_revision:
            detail = ConflictDetail(f"{self.identity}:expired", expected, self._history_revision)
            raise ReactiveConflictError(detail, "replicated history changed after inverse planning")

    def close(self) -> None:
        """Release this document and retire its ID for the rest of the replica's lifetime."""
        self.closed = True
        if self._owner is not None:
            owner, self._owner = self._owner(), None
            if owner is not None:
                owner._documents[self.document_id] = None
        self._snapshot = None
        self._listeners.clear()
        self._clear_version_subscribers()
        self._update_listeners.clear()
        self._notifications.clear()
        self._pending_updates.clear()
        self._seen_updates.clear()
        self._seen_update_ids.clear()
        self._acknowledged_sequence = self._outbound_sequence

    def _edit(self, change: Callable[[ReplicaBranch[Any]], None], *, history_revision: int | None = None) -> None:
        """Stage one change on this transaction's branch and make its readers look again."""
        self._ensure_open()
        participant = enlist(self, lambda: _ReplicationParticipant(self, history_revision=history_revision))
        if participant is None:
            message = "replicated mutations require a Squid transaction"
            raise RuntimeError(message)
        if participant.branch is None:
            message = "local edits cannot share a document with a remote import in one transaction"
            raise RuntimeError(message)
        change(participant.branch)
        participant.staged_snapshot = None
        self._stage_version()

    def _queue_update(self, update: ReplicationUpdate) -> None:
        # Publish in apply order. A subscriber or another participant's
        # finalizer may commit a dependent edit before our own finalizer runs.
        self._outbound_sequence += 1
        self._pending_updates.append(update)
        self._notifications.extend(partial(callback, update) for callback in self._update_listeners.values())

    def _notify(self) -> None:
        self._notifications.append(self._publish_version)
        if self._listeners:
            snapshot = self.snapshot()
            self._notifications.extend(partial(callback, snapshot) for callback in self._listeners.values())
        if self._notifying:
            return

        self._notifying = True
        failures: list[Exception] = []
        try:
            while self._notifications:
                try:
                    self._notifications.popleft()()
                except Exception as error:
                    failures.append(error)
        finally:
            self._notifying = False
        if failures:
            message = "replication listeners failed"
            raise ExceptionGroup(message, failures)

    def _remember_update(self, update_id: str) -> None:
        if update_id in self._seen_update_ids:
            return
        if len(self._seen_updates) == self._seen_updates.maxlen:
            expired = self._seen_updates.popleft()
            self._seen_update_ids.discard(expired)
        self._seen_updates.append(update_id)
        self._seen_update_ids.add(update_id)

    def _ensure_open(self) -> None:
        if self.closed:
            message = f"replicated document {self.document_id!r} is closed"
            raise ReplicaClosedError(message)

    def _require_container(self, kind: str) -> None:
        self._ensure_open()
        if kind not in self.engine.container_kinds:
            message = f"backend {self.engine.backend_id!r} does not support {kind!r} containers"
            raise UnsupportedReplicationContainerError(message)


class Replica:
    """Own cached documents and their listeners for one replica incarnation.

    Closing the replica closes every document. Use distinct backend operation identities for concurrent
    replicas. When restarting with an old identity, import its checkpoint or peer state
    before making local mutations so the backend can restore its operation clock.
    """

    def __init__(self, replica_id: str, *, backend: ReplicationBackend) -> None:
        self.replica_id = str.__str__(replica_id)
        self.backend = backend
        # A retired ID cannot start a second operation clock on the same peer.
        self._documents: dict[str, ReplicatedDocument | None] = {}
        self.closed = False

    def open(self, document_id: str) -> ReplicatedDocument:
        """Open or reuse a document whose identifiers fit the update envelope."""
        if self.closed:
            message = "replicated scope is closed"
            raise ReplicaClosedError(message)
        document_id = str.__str__(document_id)
        if document_id not in self._documents:
            engine = self.backend.open_engine(self.replica_id, document_id)
            document = ReplicatedDocument(document_id, engine)
            document._owner = weakref.ref(self)
            self._documents[document_id] = document
            return document
        document = self._documents[document_id]
        if document is None:
            message = f"document {document_id!r} is closed; restore its checkpoint in a new replica"
            raise ReplicaClosedError(message)
        return document

    @property
    def active_documents(self) -> tuple[str, ...]:
        """Return the document identities whose authority this scope still owns."""
        return tuple(name for name, document in self._documents.items() if document is not None)

    def close(self) -> None:
        for document in self._documents.values():
            if document is not None:
                document.close()
        self._documents.clear()
        self.closed = True
