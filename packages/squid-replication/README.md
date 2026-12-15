# squid-replication

Optional replicated-state integration for Squid actions. The package keeps backend containers
private, exposes immutable Python snapshots, stages mutations as transaction participants, and
routes decoded remote updates through the same runtime commit gate as local actions.

This is an alpha release. The Python API may change before 1.0.

The deterministic `ReferenceBackend` is a reference/conformance backend for counters and tagged sets.
It proves operation identity, idempotent delivery, convergence, semantic inverse planning, and mixed
ordinary/replicated atomicity; it is not a networking or durable-storage product.

The `loro` extra contains the production generalized backend pinned to the version audited in
`docs/plans/completed/68-replicated-backend-report.md`. It exposes named text, list, movable-list, map, tree,
exact counter, and tagged-set containers. The `pycrdt` extra is public but experimental: it is a
conformance backend for evaluating interoperability and does not carry the production guarantees of
the Loro adapter.

```console
pip install 'squid-replication[loro]==0.1.0a1'
pip install 'squid-replication[pycrdt]==0.1.0a1'
```

```python
from squid_replication import ReferenceBackend, Replica
from squid_reactivity import transaction

scope = Replica("replica-a", backend=ReferenceBackend())
document = scope.open("project-7")

with transaction():
    document.counter("votes").increment(1)
    document.set("tags").add("reviewed")

assert document.counter("votes").value == 1
scope.close()
```

`Replica.close()` ends every document, subscription, and mutation authority it owns.

For Loro, inject one backend per replica incarnation and persist its `peer_id` with that incarnation:

```python
from squid_replication import LoroBackend, Replica

scope = Replica("worker-7:incarnation-42", backend=LoroBackend(peer_id=stored_peer_id))
document = scope.open("submission-123")
```

Every public value is a deeply immutable Python snapshot; mutable Loro containers never escape the
adapter. A history entry automatically leases the frontier needed by its action token. Calling
`document.compact_history()` emits a shallow in-memory document no newer than the oldest lease; a
released token beyond that boundary returns a typed conflict. `document.checkpoint()` returns a full
transport envelope suitable for host-owned authenticated storage, and `document.version()` supplies the
opaque value used by `export_since(version)` for incremental transfers.

`ReplicationResyncRequiredError` means the sender's queue overflowed during `drain_updates()`
or a Loro `import_update()` needs earlier changes. Retry the import after delivering the missing
updates, or resync from the receiver's version. When the history is too old, Loro
sends a checkpoint. It can replace an older replica only if it includes all its
changes and that replica has no live history leases. If peers diverged before
compaction, reconcile against an archived copy with the missing history.
Acknowledge delivery only after success. Later commits stay queued.

```python
resync = document.prepare_resync(peer_version)
await transport.deliver(resync.payload)
document.acknowledge_resync(resync)
```

Undo policy is type-aware. Text reversals use a frontier diff filtered to the affected text roots;
counters and sets emit semantic inverse operations; maps, replacements, and moves require their recorded
action authority still to win. If any guarded path was superseded, planning returns one conflict and the
whole mixed action changes nothing. Raw document-wide frontier reversal is never used by the production
adapter.

The host still owns transport, authentication, authorization, durable storage, and task lifetime. Incoming
envelopes and tokens are schema-checked and size-bounded, but the payload hash is an integrity checksum, not
an authentication mechanism. Representative p50/p95/p99 fixtures and generous regression ceilings live in
`scripts/benchmarks/fixtures/loro_document_v1.json`.
