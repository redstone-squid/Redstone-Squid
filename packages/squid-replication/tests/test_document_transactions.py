"""Document transaction guarantees shared by the reference and Loro engines."""

import anyio
import pytest

from squid_reactivity import ReactiveConflictError, transaction
from squid_reactivity.testing import InterleavingHarness
from squid_replication import LoroBackend, ReferenceBackend, Replica, ReplicatedDocument

type Documents = tuple[ReplicatedDocument, ReplicatedDocument]


@pytest.fixture(params=["reference", "loro"])
def documents(request: pytest.FixtureRequest) -> Documents:
    def open_document(name: str, peer: int) -> ReplicatedDocument:
        backend = ReferenceBackend() if request.param == "reference" else LoroBackend(peer_id=peer)
        return Replica(name, backend=backend).open("project")

    return open_document("a", 1), open_document("b", 2)


def test_duplicate_and_reordered_delivery_converges(documents: Documents) -> None:
    first, second = documents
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


def test_nested_import_is_retryable_after_outer_rollback(documents: Documents) -> None:
    source, target = documents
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


def test_nested_import_rejects_competing_work_on_the_same_document(documents: Documents) -> None:
    source, target = documents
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


async def test_cancelled_import_can_be_retried_without_echoing_it(documents: Documents) -> None:
    source, target = documents
    with transaction():
        source.counter("votes").increment()
    update = source.checkpoint()
    notifications: list[int] = []
    target.subscribe(lambda snapshot: notifications.append(snapshot.counter("votes")))

    with anyio.CancelScope() as scope, transaction():
        target.import_update(update)
        scope.cancel()
        await anyio.lowlevel.checkpoint()

    assert scope.cancelled_caught
    assert target.deduplication_count == 0
    assert target.counter("votes").value == 0
    assert notifications == []
    target.import_update(update)
    target.import_update(update)
    assert notifications == [1]
    assert target.pending_update_count == 0


def test_remote_commit_invalidates_a_staged_edit_and_allows_retry(documents: Documents) -> None:
    source, target = documents
    with transaction():
        source.counter("votes").increment(2)
    update = source.checkpoint()
    schedule = InterleavingHarness()
    schedule.at("transaction.close_staging", lambda: target.import_update(update))

    with schedule.installed(), pytest.raises(ReactiveConflictError), transaction():
        target.counter("votes").increment(3)

    assert target.counter("votes").value == 2
    assert target.pending_update_count == 0
    with transaction():
        target.counter("votes").increment(3)
    assert target.pending_update_count == 1
    source.import_update(target.export_since())
    assert source.counter("votes").value == target.counter("votes").value == 5
