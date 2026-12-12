"""Local inspection traces explain validation without retaining live models."""

import gc
import weakref
from contextvars import copy_context

import pytest

from squid_reactivity import Reactive, computed, effect, state
from squid_reactivity.diagnostics import (
    Computation,
    Invalidation,
    ListenerDecision,
    inspect_model,
    trace,
)
from squid_reactivity.resources import resource


class Counter(Reactive):
    count: int = state(1)

    @computed
    def parity(self) -> int:
        return self.count % 2

    @computed
    def odd(self) -> bool:
        return bool(self.parity)

    @resource
    async def loaded(self) -> int:
        return self.count


def test_trace_links_changed_fields_to_computations_and_listeners() -> None:
    counter = Counter()
    seen: list[bool] = []
    with effect(lambda: seen.append(counter.odd)) as listener, trace() as recording:
        counter.count = 3
        counter.count = 4

    assert seen == [True, False]
    changes = [event for event in recording.events if isinstance(event, Invalidation)]
    decisions = [event for event in recording.events if isinstance(event, ListenerDecision)]
    assert [event.run for event in decisions] == [False, True]
    assert all(event.identity == id(listener) for event in decisions)
    snapshot = inspect_model(counter)
    assert snapshot.inputs("odd") == ("parity",)
    assert snapshot.inputs("parity") == ("count",)
    fields, nodes = snapshot.cells, snapshot.computed
    assert [(event.identity, event.source_id) for event in changes] == [
        (nodes["parity"].identity, fields["count"].identity),
        (nodes["parity"].identity, fields["count"].identity),
        (nodes["odd"].identity, nodes["parity"].identity),
        (decisions[1].observation_id, nodes["odd"].identity),
    ]
    assert changes[0].source_name == "Counter.count"
    assert changes[0].expected_version < changes[0].actual_version
    evaluations = [event for event in recording.events if isinstance(event, Computation)]
    assert {event.outcome for event in evaluations} == {"equal", "hit", "changed"}
    assert all((event.duration_ns is None) == (event.outcome == "hit") for event in evaluations)


def test_trace_is_bounded_and_expires_in_copied_contexts() -> None:
    counter = Counter()
    with trace(limit=1) as outer:
        inherited = copy_context()
        assert counter.odd
        with trace() as inner:
            assert counter.parity
        assert counter.odd
    inherited.run(getattr, counter, "parity")
    assert [event.name for event in outer.events] == ["Counter.odd"]
    assert [event.name for event in inner.events] == ["Counter.parity"]
    reference = weakref.ref(counter)
    del counter
    gc.collect()
    assert reference() is None


async def test_trace_records_resource_invalidation_on_read() -> None:
    counter = Counter()
    assert await counter.loaded == 1
    with trace() as recording:
        counter.count = 2
        assert counter.loaded.pending
    (change,) = recording.events
    assert isinstance(change, Invalidation)
    assert change.identity == id(counter.loaded)
    assert change.source_name == "Counter.count"


def test_failed_evaluation_propagates_without_recording_the_error_message() -> None:
    class Broken(Reactive):
        @computed
        def value(self) -> int:
            raise ValueError("private message")

    with trace() as recording, pytest.raises(ValueError, match="private message"):
        _ = Broken().value
    (event,) = recording.events
    assert isinstance(event, Computation)
    assert event.outcome == "failed"
    assert "private message" not in repr(event)
