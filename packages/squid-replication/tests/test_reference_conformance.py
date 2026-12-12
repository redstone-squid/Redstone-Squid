"""Check how replicated documents join reactive transactions and UI history.

ReferenceBackend provides deterministic counters and sets, so these tests isolate
transaction staging, update delivery, and selective undo from native CRDT bindings.
"""

import contextvars
import gc
import json
import uuid
import weakref

import pytest

from squid_reactivity import Reactive, ReactiveConflictError, addresses, state, transaction
from squid_reactivity._access import _CURRENT_TRANSACTION
from squid_reactivity.diagnostics import EventLedger, observe_events
from squid_reactivity.subscriptions import Subscriptions
from squid_reactivity.testing import InterleavingHarness
from squid_reactivity.topics import CellAddress
from squid_reactivity.transactions import ChangeReport, ConflictDetail, TransactionCommit, strong_read
from squid_replication import (
    PreparedReplicationInverse,
    ReferenceBackend,
    ReferenceEngine,
    ReplicaClosedError,
    ReplicationChangeToken,
    ReplicationResyncRequiredError,
    ReplicationUpdate,
    UnsupportedReplicationContainerError,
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


def test_document_reads_produce_subscribable_dependencies() -> None:
    document = Replica("a").open("project")
    votes = document.counter("votes")
    dependencies = addresses(lambda: votes.value)
    assert dependencies == (CellAddress(document, "version"),)
    seen: list[int] = []
    subscriptions = Subscriptions(lambda _address: seen.append(votes.value))
    subscriptions.stage(dependencies)
    subscriptions.commit()

    with transaction():
        votes.increment(2)
        assert seen == []
    assert seen == [2]

    with pytest.raises(ValueError, match="discard"), transaction():
        votes.increment(3)
        raise ValueError("discard")
    assert seen == [2]
    subscriptions.close()
    with transaction():
        votes.increment(1)
    assert seen == [2]


def test_reference_backend_refuses_container_classes_it_cannot_merge() -> None:
    document = Replica("a").open("project")

    with pytest.raises(UnsupportedReplicationContainerError, match="does not support 'text'"):
        document.text("title")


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


def test_duplicate_and_reordered_delivery_converges() -> None:
    first = Replica("a").open("project")
    second = Replica("b").open("project")
    with transaction():
        first.counter("votes").increment(2)
        first.set("tags").add("red")
    update_a = first.export_since()
    with transaction():
        second.counter("votes").increment(3)
        second.set("tags").add("blue")
    update_b = second.export_since()

    first.import_update(update_b)
    second.import_update(update_a)
    first.import_update(update_b)
    second.import_update(update_a)

    assert first.snapshot() == second.snapshot()
    assert first.counter("votes").value == 5
    assert first.set("tags").value == frozenset({"red", "blue"})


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


def test_failed_snapshot_listener_does_not_drop_committed_updates() -> None:
    document = Replica("a").open("project")
    peer = Replica("b").open("project")

    def fail(_snapshot: object) -> None:
        raise ValueError("broken listener")

    document.subscribe(fail)
    with transaction():
        document.counter("votes").increment()
    (update,) = document.drain_updates()
    peer.import_update(update.encode())
    assert peer.snapshot() == document.snapshot()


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


@pytest.mark.parametrize("version", [None, True, 1.0, "1"])
def test_envelope_requires_an_explicit_integer_schema(version: object) -> None:
    body = json.loads(Replica("a").open("project").checkpoint())
    if version is None:
        del body["schema"]
    else:
        body["schema"] = version
    with pytest.raises(ValueError, match="schema"):
        ReplicationUpdate.decode(json.dumps(body).encode())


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


def test_nested_import_is_retryable_after_outer_rollback() -> None:
    source = Replica("a").open("project")
    target = Replica("b").open("project")
    with transaction():
        source.counter("votes").increment()
    update = source.checkpoint()

    with pytest.raises(ValueError, match="discard"), transaction():
        target.import_update(update)
        raise ValueError("discard")
    assert target.deduplication_count == 0
    assert target.counter("votes").value == 0

    with transaction():
        target.import_update(update)
        target.import_update(update)
    assert target.deduplication_count == 1
    assert target.counter("votes").value == 1


def test_nested_import_rejects_competing_work_on_the_same_document() -> None:
    source = Replica("a").open("project")
    target = Replica("b").open("project")
    with transaction():
        source.counter("votes").increment()
    update = source.checkpoint()

    with pytest.raises(RuntimeError, match="remote import"), transaction():
        target.counter("votes").increment()
        target.import_update(update)
    with pytest.raises(RuntimeError, match="local edits"), transaction():
        target.import_update(update)
        target.counter("votes").increment()
    with pytest.raises(RuntimeError, match="another update"), transaction():
        target.import_update(update)
        target.import_update(source.checkpoint())
    assert target.counter("votes").value == 0
    assert target.deduplication_count == 0


def test_close_revokes_pending_edits_before_commit() -> None:
    document = Replica("a").open("project")
    model = LocalModel()
    with pytest.raises(ReplicaClosedError), transaction():
        model.selected = True
        document.counter("votes").increment()
        document.close()
    assert not model.selected
    assert document.engine.snapshot().counter("votes") == 0
    assert document.pending_update_count == 0


def test_scheduler_places_remote_import_before_local_validation() -> None:
    source = Replica("a").open("project")
    target = Replica("b").open("project")
    model = LocalModel()
    with transaction():
        source.counter("votes").increment(1)
    update = source.export_since()
    schedule = InterleavingHarness()
    schedule.at("transaction.close_staging", lambda: target.import_update(update))

    with schedule.installed(), pytest.raises(ReactiveConflictError), transaction(), strong_read():
        assert target.counter("votes").value == 0
        model.selected = True

    assert target.counter("votes").value == 1
    assert not model.selected


def test_superseded_replicated_read_rejects_local_publication() -> None:
    source = Replica("a").open("project")
    target = Replica("b").open("project")
    model = LocalModel()
    with transaction():
        source.counter("votes").increment(1)
    update = source.export_since()

    with pytest.raises(ReactiveConflictError), transaction(), strong_read():
        assert target.counter("votes").value == 0
        model.selected = True
        _outside(target.import_update, update)

    assert not model.selected
    assert target.counter("votes").value == 1


def test_a_read_only_replicated_read_does_not_block_an_unrelated_local_write() -> None:
    source = Replica("a").open("project")
    target = Replica("b").open("project")
    model = LocalModel()
    with transaction():
        source.counter("votes").increment(1)
    update = source.export_since()

    # The same shape as the strong_read() case above, minus the opt-in: a read of a cell this
    # action never writes carries no precondition, so the import does not invalidate the write.
    with transaction():
        assert target.counter("votes").value == 0
        model.selected = True
        _outside(target.import_update, update)

    assert model.selected
    assert target.counter("votes").value == 1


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


async def test_undoing_one_removal_leaves_a_concurrent_removal_of_the_same_tag_standing() -> None:
    local = Replica("a").open("project")
    remote = Replica("b").open("project")
    with transaction():
        local.set("tags").add("shared")
    remote.import_update(local.export_since())
    history = History()
    with transaction() as tx:
        history.record(tx, "drop the tag")
        local.set("tags").discard("shared")
    commits: list[TransactionCommit] = []
    with transaction() as tx:
        tx.after_commit(lambda commit: commits.append(commit))
        remote.set("tags").discard("shared")
    local.import_update(remote.export_since())

    result = await history.undo()

    assert result.applied
    assert local.set("tags").value == frozenset()

    token = commits[0].participant_changes[0].token
    inverse = token.plan_inverse()
    assert isinstance(inverse, PreparedReplicationInverse)
    with transaction():
        token.stage_inverse(inverse)
    local.import_update(remote.export_since())

    assert local.set("tags").value == frozenset({"shared"})


async def test_undoing_a_discard_of_an_absent_value_adds_nothing() -> None:
    document = Replica("a").open("project")
    history = History()
    with transaction() as tx:
        history.record(tx, "drop a value that was never there")
        document.set("tags").discard("absent")

    result = await history.undo()

    assert result.applied
    assert document.set("tags").value == frozenset()


async def test_undo_and_redo_of_a_discard_round_trip() -> None:
    document = Replica("a").open("project")
    tags = document.set("tags")
    with transaction():
        tags.add("mine")
    history = History()
    with transaction() as tx:
        history.record(tx, "drop the tag")
        tags.discard("mine")
    assert tags.value == frozenset()

    undone = await history.undo()
    assert undone.applied
    assert tags.value == frozenset({"mine"})

    redone = await history.redo()
    assert redone.applied
    assert tags.value == frozenset()

    undone_again = await history.undo()
    assert undone_again.applied
    assert tags.value == frozenset({"mine"})


def test_action_token_reloads_against_a_recreated_document() -> None:
    source = Replica("a").open("project")
    commits: list[TransactionCommit] = []
    with transaction() as tx:
        tx.after_commit(lambda commit: commits.append(commit))
        source.counter("votes").increment(2)
    token = commits[0].participant_changes[0].token
    assert isinstance(token, ReplicationChangeToken)
    encoded = token.encode()
    update = source.export_since()

    restored = Replica("restored").open("project")
    restored.import_update(update)
    reloaded = ReplicationChangeToken.decode(restored, encoded)
    inverse = reloaded.plan_inverse()
    assert isinstance(inverse, PreparedReplicationInverse)
    with transaction():
        reloaded.stage_inverse(inverse)

    assert restored.counter("votes").value == 0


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


def test_a_restarted_replica_that_mutates_before_importing_refuses_the_collision() -> None:
    original = Replica("a").open("project")
    with transaction():
        original.counter("votes").increment(2)
    history = original.export_since()

    restarted = Replica("a").open("project")
    with transaction():
        restarted.counter("votes").increment(5)

    with pytest.raises(ValueError, match="was reused"):
        restarted.import_update(history)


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


def test_prepared_inverse_cannot_cross_a_compaction_epoch() -> None:
    document = Replica("a").open("project")
    commits: list[TransactionCommit] = []
    with transaction() as tx:
        tx.after_commit(lambda commit: commits.append(commit))
        document.counter("votes").increment(2)
    token = commits[0].participant_changes[0].token
    inverse = token.plan_inverse()
    assert isinstance(inverse, PreparedReplicationInverse)
    document.expire_history_tokens()

    with pytest.raises(ReactiveConflictError, match="expired"), transaction():
        token.stage_inverse(inverse)

    assert document.counter("votes").value == 2


def test_durable_history_token_rejects_wrong_document_and_schema() -> None:
    source = Replica("a").open("source")
    commits: list[TransactionCommit] = []
    with transaction() as tx:
        tx.after_commit(lambda commit: commits.append(commit))
        source.counter("votes").increment(1)
    token = commits[0].participant_changes[0].token
    assert isinstance(token, ReplicationChangeToken)
    encoded = token.encode()

    target = Replica("b").open("target")
    with pytest.raises(ValueError, match="wrong backend or document"):
        ReplicationChangeToken.decode(target, encoded)

    payload = json.loads(encoded)
    payload["schema"] = 2
    with pytest.raises(ValueError, match="unsupported or corrupt"):
        ReplicationChangeToken.decode(source, json.dumps(payload).encode())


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


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("id", "not-an-operation-id"),
        ("value", True),
        ("tags", [42]),
        ("undoes", "a:2"),
    ],
)
def test_reference_wire_rejects_invalid_operation_fields(field: str, value: object) -> None:
    engine = ReferenceEngine("a")
    encoded = engine.encode_update((engine.operation("increment", "votes", 1),))
    payload = json.loads(encoded)
    payload["operations"][0][field] = value

    with pytest.raises(ValueError):
        engine.prepare_remote(json.dumps(payload).encode())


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


def test_duplicate_operations_remain_a_reactive_noop_after_envelope_deduplication_expires() -> None:
    source = Replica("a").open("project")
    target = Replica("b").open("project")
    with transaction():
        source.counter("votes").increment(1)
    encoded = source.export_since()
    target.import_update(encoded)
    target._seen_updates.clear()
    target._seen_update_ids.clear()
    snapshots = []
    target.subscribe(snapshots.append)
    version = target._version_cell.version
    ledger = EventLedger()
    with observe_events(ledger):
        target.import_update(encoded)

        assert target.counter("votes").value == 1
        assert target._version_cell.version == version
        assert snapshots == []
        assert ledger.results[-1].changes == ChangeReport()


def test_envelope_rejects_invalid_identifiers() -> None:
    update = ReplicationUpdate(
        "project",
        "squid-reference-v1",
        "a",
        uuid.uuid7(),
        b"payload",
    )
    body = json.loads(update.encode())
    body["update_id"] = "not-a-uuid"

    with pytest.raises(ValueError, match="identifiers"):
        ReplicationUpdate.decode(json.dumps(body).encode())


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


def test_scope_disposal_clears_documents_subscriptions_pending_exports_and_deduplication() -> None:
    source = Replica("source").open("project")
    scope = Replica("target")
    document = scope.open("project")

    class Listener:
        def receive(self, value) -> None:
            pass

    listener = Listener()
    listener_ref = weakref.ref(listener)
    document.subscribe(listener.receive)
    document.subscribe_updates(lambda update: None)
    with transaction():
        source.counter("votes").increment(1)
    document.import_update(source.export_since())
    with transaction():
        document.counter("votes").increment(1)
    assert document.subscription_count == 2
    assert document.pending_update_count == 1
    assert document.deduplication_count == 1
    assert scope.active_documents == ("project",)

    del listener
    scope.close()
    gc.collect()

    assert listener_ref() is None
    assert document.subscription_count == 0
    assert document.pending_update_count == 0
    assert document.deduplication_count == 0
    assert scope.active_documents == ()


def test_remote_deduplication_retention_is_bounded() -> None:
    document = Replica("a").open("project")

    for index in range(10_005):
        document._remember_update(str(index))

    assert document.deduplication_count == 10_000
    assert "0" not in document._seen_update_ids


def test_pending_outbound_retention_is_bounded() -> None:
    document = Replica("source").open("project")

    for _ in range(1_005):
        with transaction():
            document.counter("votes").increment(1)

    assert document.pending_update_count == 1_000
    assert document.dropped_update_count == 5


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


def test_resync_acknowledgment_leaves_new_overflow_and_accepts_reordered_delivery() -> None:
    document = Replica("source").open("project")
    other = Replica("source").open("project")
    with transaction():
        document.counter("votes").increment(1)
    first = document.prepare_resync()

    for _ in range(1_002):
        with transaction():
            document.counter("votes").increment(1)

    with pytest.raises(ValueError, match="different document"):
        other.acknowledge_resync(first)
    document.acknowledge_resync(first)
    assert document.dropped_update_count == 2
    with pytest.raises(ReplicationResyncRequiredError):
        document.drain_updates()

    second = document.prepare_resync()
    with transaction():
        document.counter("votes").increment(2)
    document.acknowledge_resync(second)
    document.acknowledge_resync(first)
    document.acknowledge_resync(second)
    assert document.dropped_update_count == 0
    assert len(document.drain_updates()) == 1


def test_a_document_within_its_outbound_bound_never_demands_a_resync() -> None:
    document = Replica("source").open("project")

    for _ in range(1_000):
        with transaction():
            document.counter("votes").increment(1)

    assert document.resync_required is False
    assert document.dropped_update_count == 0
    assert len(document.drain_updates()) == 1_000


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


async def test_replicated_redo_and_second_undo_follow_fresh_semantic_tokens() -> None:
    local = Replica("a").open("project")
    remote = Replica("b").open("project")
    history = History()
    with transaction() as tx:
        history.record(tx, "vote and tag")
        local.counter("votes").increment(2)
        local.set("tags").add("mine")
    remote.import_update(local.export_since())
    with transaction():
        remote.counter("votes").increment(3)
        remote.set("tags").add("theirs")
    local.import_update(remote.export_since())

    undone = await history.undo()
    redone = await history.redo()
    undone_again = await history.undo()

    assert undone.applied and redone.applied and undone_again.applied
    assert local.counter("votes").value == 3
    assert local.set("tags").value == frozenset({"theirs"})
