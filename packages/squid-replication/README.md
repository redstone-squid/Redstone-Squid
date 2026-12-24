# squid-replication

Optional replicated-state integration for Squid actions. The package keeps backend containers
private, exposes immutable Python snapshots, stages mutations as transaction participants, and
routes decoded remote updates through the same runtime commit gate as local actions.

The API is in alpha. [Build the wheels](https://redstone-squid.github.io/Redstone-Squid/squid-ui/#install-from-source) first.

Use `ReferenceBackend` to exercise counters, tagged sets and undo in tests.
For collaborative documents, install the `loro` extra. It also supports text, lists,
movable lists, maps and trees. The experimental `pycrdt` extra is a standalone
text adapter for comparing backends.

```console
python -m pip install --find-links dist 'squid-replication[loro]==0.1.0a1'
python -m pip install --find-links dist 'squid-replication[pycrdt]==0.1.0a1'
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

`Replica.open()` checks that the document and replica IDs fit in the update's
100,000-byte routing budget, including JSON escaping and envelope metadata.
Closing a document retires its ID on this replica. `Replica.close()` closes all
documents. To reuse a peer ID, import its latest checkpoint before editing.

For Loro, inject one backend per replica incarnation and persist its `peer_id` with that incarnation:

```python
from squid_replication import LoroBackend, Replica

scope = Replica("worker-7:incarnation-42", backend=LoroBackend(peer_id=stored_peer_id))
document = scope.open("submission-123")
```

Reads share an immutable snapshot until a commit. Map and list values use Python equality.
To detect changes such as `True` to `1` or `0.0` to `-0.0`, keep a listener with
`listener = on_change(document.snapshot, callback)` from `squid_reactivity`.

Give each movable item and tree node a distinct UUID across peers, or let the container generate one.
A history entry automatically leases the frontier needed by its action token. Calling
`document.compact_history()` emits a shallow in-memory document no newer than the oldest lease; a
released token beyond that boundary returns a typed conflict. `document.checkpoint()` returns a full
transport envelope suitable for host-owned authenticated storage, and `document.version()` supplies the
opaque value used by `export_since(version)` for incremental transfers.

`ReplicationResyncRequiredError` means the sender's queue overflowed during `drain_updates()`
or a Loro `import_update()` needs earlier changes. Retry the import after delivering the missing
updates, or resync from the receiver's version. Loro sends a checkpoint when
history is too old or the delta exceeds 1 MiB. Checkpoints include state and
history and allow up to 24 MiB before Base64 encoding. Compact retained history
if the checkpoint grows too large. It can replace an older replica only if it includes all its
changes and that replica has no live history leases. If peers diverged before
compaction, reconcile against an archived copy with the missing history.
Acknowledge delivery only after success. Later commits stay queued.

```python
resync = document.prepare_resync(peer_version)
await transport.deliver(resync.payload)
document.acknowledge_resync(resync)
```

Text undo reverses the action at its original revision and merges the result,
preserving later insertions. Counters and sets reverse individual operations.
Undoing a replacement or move checks that the action still owns the value.
Undoing a tree insertion also checks for later changes to its descendants.
A conflict leaves the entire action unchanged.

Undoing a deletion restores the item or tree node as a new native element. If a peer moved or
restored it at the same time, every replica shows the same one of the two, and deleting it removes both.

The host owns storage, transport and access control. Authenticate peers before
importing updates. The checksum detects corruption and cannot verify who sent an update.
