"""Check how replicated documents join reactive transactions and UI history.

ReferenceBackend provides deterministic counters and sets, so these tests isolate
transaction staging, update delivery, and selective undo from native CRDT bindings.
"""

import contextvars
import json

import pytest

from squid_reactivity import Reactive, state, transaction
from squid_reactivity._access import _CURRENT_TRANSACTION
from squid_reactivity.diagnostics import EventLedger, observe_events
from squid_reactivity.transactions import ConflictDetail, TransactionCommit
from squid_replication import (
    PreparedReplicationInverse,
    ReferenceBackend,
    ReferenceEngine,
    ReplicaClosedError,
    ReplicationResyncRequiredError,
    ReplicationUpdate,
)
from squid_replication import (
    Replica as _Replica,
)
from squid_replication.reference import PreparedReferenceUpdate, ReferenceOperation
from squid_ui.runtime import History

_REFERENCE_BACKEND = ReferenceBackend()


def Replica(replica_id: str) -> _Replica:
    return _Replica(replica_id, backend=_REFERENCE_BACKEND)


class LocalModel(Reactive):
    selected: bool = state(False)


def _outside(callback, *args) -> None:
    # Observe or import committed state without joining the transaction under test.
    outside = contextvars.copy_context()
    outside.run(_CURRENT_TRANSACTION.set, None)
    outside.run(callback, *args)


def test_staging_reads_its_branch_without_mutating_canonical_state() -> None:
    document = Replica("a").open("project")
    votes = document.counter("votes")

    with transaction():
        votes.increment(2)
        assert votes.value == 2
        seen: list[int] = []
        _outside(lambda: seen.append(votes.value))
        assert seen == [0]

    assert votes.value == 2


def test_failed_mixed_cell_counter_set_action_changes_nothing() -> None:
    document = Replica("a").open("project")
    model = LocalModel()

    with pytest.raises(RuntimeError, match="failed"), transaction():
        model.selected = True
        document.counter("votes").increment(1)
        document.set("tags").add("urgent")
        raise RuntimeError("failed")

    assert not model.selected
    assert document.counter("votes").value == 0
    assert document.set("tags").value == frozenset()


def test_committed_local_updates_are_routed_and_attributed_after_commit() -> None:
    document = Replica("replica-a").open("project")
    observed: list[ReplicationUpdate] = []
    document.subscribe_updates(observed.append)

    with transaction():
        document.counter("votes").increment(1)
        assert observed == []

    update = observed[0]
    assert update.document_id == "project"
    assert update.backend_id == "squid-reference-v1"
    assert update.source_replica_id == "replica-a"
    assert update.origin_transaction_id is not None
    assert document.drain_updates() == (update,)


def test_transport_envelope_rejects_wrong_document_and_tampering() -> None:
    source = Replica("a").open("source")
    target = Replica("b").open("target")
    with transaction():
        source.counter("votes").increment(1)
    encoded = source.export_since()

    with pytest.raises(ValueError, match="targets"):
        target.import_update(encoded)

    body = json.loads(encoded)
    for digest in ("0" * 64, "é"):
        body["hash"] = digest
        with pytest.raises(ValueError, match="hash"):
            source.import_update(json.dumps(body).encode())


def test_three_replicas_converge_for_every_delivery_order() -> None:
    replicas = [Replica(name).open("project") for name in ("a", "b", "c")]
    for index, replica in enumerate(replicas, start=1):
        with transaction():
            replica.counter("votes").increment(index)
            replica.set("tags").add(f"tag-{index}")
    updates = [replica.export_since() for replica in replicas]

    for replica, order in zip(replicas, ((2, 1, 0), (0, 2, 1), (1, 0, 2)), strict=True):
        for index in order:
            replica.import_update(updates[index])

    assert len({replica.snapshot() for replica in replicas}) == 1
    assert replicas[0].counter("votes").value == 6


def test_remote_import_invalidates_and_has_a_remote_action_result() -> None:
    source = Replica("a").open("project")
    target = Replica("b").open("project")
    with transaction():
        source.counter("votes").increment(1)
    updates = source.export_since()
    snapshots = []
    target.subscribe(snapshots.append)
    ledger = EventLedger()
    with observe_events(ledger):
        target.import_update(updates)

        assert snapshots[-1].counter("votes") == 1
        assert ledger.results[-1].kind == "remote"
        assert ledger.results[-1].actor is not None
        assert ledger.results[-1].actor.identity == "a"
        assert ledger.results[-1].metadata == ()


def test_action_token_selectively_inverts_counter_and_add_after_remote_work() -> None:
    local = Replica("a").open("project")
    remote = Replica("b").open("project")
    commits: list[TransactionCommit] = []
    with transaction() as tx:
        tx.after_commit(lambda commit: commits.append(commit))
        local.counter("votes").increment(2)
        local.set("tags").add("mine")
    remote.import_update(local.export_since())
    with transaction():
        remote.counter("votes").increment(3)
        remote.set("tags").add("theirs")
    local.import_update(remote.export_since())

    token = commits[0].participant_changes[0].token
    inverse = token.plan_inverse()
    assert isinstance(inverse, PreparedReplicationInverse)
    with transaction():
        token.stage_inverse(inverse)

    assert local.counter("votes").value == 3
    assert local.set("tags").value == frozenset({"theirs"})


def test_a_restarted_replica_restores_its_clock_from_imported_history() -> None:
    original = Replica("a").open("project")
    with transaction():
        original.counter("votes").increment(2)
        original.set("tags").add("mine")
    history = original.export_since()

    restarted = Replica("a").open("project")
    restarted.import_update(history)
    with transaction():
        restarted.counter("votes").increment(5)

    assert restarted.counter("votes").value == 7
    peer = Replica("b").open("project")
    peer.import_update(restarted.export_since())
    assert peer.counter("votes").value == 7


def test_applying_a_reused_identity_with_different_content_records_nothing() -> None:
    engine = ReferenceEngine("a")
    recorded = engine.operation("increment", "votes", 2)
    engine.apply(PreparedReferenceUpdate(None, (recorded,)))
    forged = ReferenceOperation(recorded.identity, "increment", "votes", 5)
    fresh = engine.operation("increment", "votes", 1)

    with pytest.raises(ValueError, match="was reused"):
        engine.apply(PreparedReferenceUpdate(None, (fresh, forged)))

    assert engine.snapshot().counter("votes") == 2


def test_compaction_epoch_expires_retained_history_tokens_without_fallback() -> None:
    document = Replica("a").open("project")
    commits: list[TransactionCommit] = []
    with transaction() as tx:
        tx.after_commit(lambda commit: commits.append(commit))
        document.counter("votes").increment(2)
    token = commits[0].participant_changes[0].token

    document.expire_history_tokens()
    conflict = token.plan_inverse()

    assert isinstance(conflict, ConflictDetail)
    assert conflict.target_id == "replicated:project:expired"
    assert document.counter("votes").value == 2


@pytest.mark.parametrize(
    "payload",
    [
        b"not-json",
        json.dumps({"backend": "wrong", "schema": 1, "kind": "update", "operations": []}).encode(),
        json.dumps({"backend": "squid-reference-v1", "schema": 2}).encode(),
    ],
)
def test_corrupted_wrong_backend_and_wrong_schema_updates_are_rejected(payload: bytes) -> None:
    document = Replica("a").open("project")

    with pytest.raises(ValueError):
        document.import_update(payload)


def test_oversized_updates_are_rejected_before_decoding() -> None:
    document = Replica("a").open("project")

    with pytest.raises(ValueError, match="maximum encoded size"):
        document.import_update(b" " * 1_500_001)


def test_duplicate_update_identity_is_ignored_before_backend_prepare() -> None:
    source = Replica("a").open("project")
    target = Replica("b").open("project")
    with transaction():
        source.counter("votes").increment(1)
    encoded = source.export_since()

    target.import_update(encoded)
    target.import_update(encoded)

    assert target.counter("votes").value == 1


def test_scope_disposal_prevents_late_import_and_mutation() -> None:
    scope = Replica("a")
    document = scope.open("project")
    scope.close()

    with pytest.raises(ReplicaClosedError):
        document.import_update(b"{}")
    with pytest.raises(ReplicaClosedError), transaction():
        document.counter("votes").increment(1)
    with pytest.raises(ReplicaClosedError):
        document.drain_updates()
    with pytest.raises(ReplicaClosedError):
        document.subscribe(lambda snapshot: None)
    with pytest.raises(ReplicaClosedError):
        document.subscribe_updates(lambda update: None)


def test_outbound_overflow_requires_a_resync_before_draining_again() -> None:
    document = Replica("source").open("project")
    peer = Replica("peer").open("project")

    for _ in range(1_005):
        with transaction():
            document.counter("votes").increment(1)

    assert document.resync_required
    with pytest.raises(ReplicationResyncRequiredError, match="dropped 5 outbound updates"):
        document.drain_updates()

    resync = document.prepare_resync(peer.version())
    with transaction():
        document.counter("votes").increment(3)
    peer.import_update(resync.payload)
    document.acknowledge_resync(resync)

    assert peer.counter("votes").value == 1_005
    (later,) = document.drain_updates()
    peer.import_update(later.encode())
    assert peer.counter("votes").value == 1_008
    assert document.dropped_update_count == 0
    assert not document.resync_required
    with transaction():
        document.counter("votes").increment(1)
    assert len(document.drain_updates()) == 1


async def test_history_coordinates_cell_and_semantic_replicated_inverse() -> None:
    local = Replica("a").open("project")
    remote = Replica("b").open("project")
    model = LocalModel()
    history = History()
    with transaction() as tx:
        history.record(tx, "vote and select")
        model.selected = True
        local.counter("votes").increment(2)
        local.set("tags").add("mine")
    remote.import_update(local.export_since())
    with transaction():
        remote.counter("votes").increment(3)
        remote.set("tags").add("theirs")
    local.import_update(remote.export_since())

    result = await history.undo()

    assert result.applied
    assert not model.selected
    assert local.counter("votes").value == 3
    assert local.set("tags").value == frozenset({"theirs"})
