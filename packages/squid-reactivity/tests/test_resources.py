import asyncio

import anyio
import pytest

from squid_reactivity import Reactive, computed, observe_reads, state, transaction
from squid_reactivity.diagnostics import EventLedger, ResourceEventSnapshot, observe_events
from squid_reactivity.resources import (
    AtomicResourcePending,
    Failed,
    Pending,
    PendingMode,
    Ready,
    Resource,
    abandon_superseded_loads,
    resource,
)
from squid_reactivity.subscriptions import Subscriptions
from squid_reactivity.topics import LocalTopicBus, watch
from squid_reactivity.transactions import TransactionContext


class Source(Reactive):
    key = state("first")

    def __init__(self) -> None:
        self.invalidations = 0

    def invalidate(self) -> None:
        self.invalidations += 1

    @resource
    async def value(self) -> str:
        return self.key.upper()


async def test_atomic_pending_identifies_the_resource_to_resolve() -> None:
    class Model(Reactive):
        @resource(pending=PendingMode.ATOMIC)
        async def value(self) -> int:
            return 42

    model = Model()
    with pytest.raises(AtomicResourcePending) as pending:
        _ = model.value.status

    assert pending.value.resource is model.value
    await pending.value.resource.resolve()
    assert model.value.status == Ready(42)


async def test_resource_tracks_state_and_repends_after_a_source_moves() -> None:
    source = Source()

    assert await source.value.reload() == Ready("FIRST")
    source.key = "second"

    assert source.value.status == Pending(Ready("FIRST"))
    assert await source.value.reload() == Ready("SECOND")


async def test_latest_ready_distinguishes_empty_results_from_missing_results() -> None:
    async def unavailable() -> str | None:
        raise OSError("offline")

    resource = Resource(Source(), unavailable, name="optional")
    assert resource.latest_ready is None
    assert isinstance(await resource.resolve(), Failed)
    assert resource.latest_ready is None

    resource.replace(None)
    resource.invalidate()
    assert resource.latest_ready == Ready(None)
    assert isinstance(await resource.resolve(), Failed)
    assert resource.latest_ready == Ready(None)
    with pytest.raises(ValueError, match="rollback"), transaction():
        resource.replace("staged")
        assert resource.latest_ready == Ready("staged")
        raise ValueError("rollback")
    assert resource.latest_ready == Ready(None)


async def test_publish_during_load_discards_the_result() -> None:
    bus = LocalTopicBus()
    topic = bus.topic("build", "42")
    started = asyncio.Event()
    resume = asyncio.Event()

    class Watched(Reactive):
        @resource
        async def value(self) -> str:
            watch(topic)
            started.set()
            await resume.wait()
            return "loaded"

    owner = Watched()
    loaded = []

    async def load() -> None:
        loaded.append(await owner.value.reload())

    async with anyio.create_task_group() as tasks:
        tasks.start_soon(load)
        await started.wait()
        topic.publish()
        resume.set()

    assert loaded == [Pending()]
    assert owner.value.status == Pending()
    assert await owner.value == "loaded"


@pytest.mark.parametrize("fail", [False, True])
async def test_repeated_read_cannot_hide_a_change_during_load(fail: bool) -> None:
    started = asyncio.Event()
    resume = asyncio.Event()

    class Model(Reactive):
        key = state("first")

        @resource
        async def value(self) -> str:
            before = self.key
            started.set()
            await resume.wait()
            after = self.key
            if fail and before != after:
                raise ValueError("obsolete")
            return before + after

    model = Model()
    model.value.replace("previous")
    async with anyio.create_task_group() as tasks:
        tasks.start_soon(model.value.reload)
        await started.wait()
        model.key = "second"
        resume.set()

    assert model.value.status == Pending(Ready("previous"))
    assert await model.value == "secondsecond"


async def test_replacement_detaches_the_obsolete_loader_and_keeps_its_known_inputs() -> None:
    started = asyncio.Event()
    resume = asyncio.Event()

    class Model(Reactive):
        key = state("first")
        tail = state("tail")

        @resource
        async def value(self) -> str:
            key = self.key
            started.set()
            await resume.wait()
            return key + self.tail

    model = Model()
    async with anyio.create_task_group() as tasks:
        tasks.start_soon(model.value.resolve)
        await started.wait()
        model.key = "second"
        model.value.replace("edited")
        assert model.value.status == Ready("edited")
        resume.set()

    model.tail = "changed"
    assert model.value.status == Ready("edited")
    model.key = "third"
    assert model.value.status == Pending(Ready("edited"))


async def test_resolve_tracks_the_result_and_ignores_subscriber_reads() -> None:
    class Model(Reactive):
        unrelated = state(0)

        @resource
        async def inner(self) -> str:
            return "first"

        @resource
        async def outer(self) -> str:
            status = await self.inner.resolve()
            assert isinstance(status, Ready)
            return status.value

    model = Model()
    seen = []
    unsubscribe = model.inner.address.subscribe(lambda _: seen.append(model.unrelated))
    assert await model.outer == "first"
    assert seen == [0]
    model.unrelated = 1
    assert model.inner.status == model.outer.status == Ready("first")
    model.inner.replace("second")
    assert model.outer.status == Pending(Ready("first"))
    assert await model.outer == "second"
    unsubscribe()


async def test_resource_replace_joins_the_transaction() -> None:
    source = Source()
    await source.value.reload()

    with pytest.raises(RuntimeError), transaction():
        source.value.replace("EDITED")
        assert source.value.value == "EDITED"
        raise RuntimeError("abort")

    assert source.value.value == "FIRST"


async def test_shared_resource_publishes_its_cell_address() -> None:
    published = []

    class Preferences(Reactive):
        @resource
        async def theme(self) -> str:
            return "dark"

    preferences = Preferences()
    address = preferences.theme.address
    assert address is not None
    subscriptions = Subscriptions(published.append)
    subscriptions.stage([address])
    subscriptions.commit()

    await preferences.theme.reload()

    # Reload announces both pending and settled status.
    assert published == [address, address]
    subscriptions.close()


async def test_cancelled_load_attempt_remains_pending_and_retryable() -> None:
    attempts = 0

    class Retryable(Reactive):
        @resource
        async def value(self) -> str:
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                await anyio.sleep_forever()
            return "ready"

    owner = Retryable()

    with anyio.move_on_after(0.01):
        await owner.value

    assert isinstance(owner.value.status, Pending)
    assert await owner.value == "ready"
    assert attempts == 2


async def test_resource_generations_are_causal_without_profiler_retention() -> None:
    source = Source()
    ledger = EventLedger()
    with observe_events(ledger):
        action = TransactionContext.create("refresh")
        with action.as_origin().activate():
            await source.value.reload()

        events = [event for event in ledger.events if isinstance(event, ResourceEventSnapshot)]
        assert [event.status for event in events] == ["started", "ready"]
        assert {event.generation_id for event in events} == {events[0].generation_id}
        assert events[0].cause == action.causal_ref()
        assert events[0].root_transaction_id == str(action.root_transaction_id)


async def test_an_abandoned_load_does_not_subscribe_the_live_value_to_its_reads() -> None:
    """A superseded loader keeps running, and what it reads on the way out is not a dependency."""
    released = asyncio.Event()

    class Mixer(Reactive):
        abandoned = state(0)
        live = state(0)

        def __init__(self) -> None:
            self.attempt = 0

        @resource
        async def value(self) -> str:
            self.attempt += 1
            if self.attempt == 1:
                # Reads its cell only after the generation that replaces it has finished.
                await released.wait()
                return f"stale-{self.abandoned}"
            return f"live-{self.live}"

    owner = Mixer()
    async with anyio.create_task_group() as tasks:
        tasks.start_soon(owner.value.resolve)
        await asyncio.sleep(0)
        owner.value.invalidate()
        tasks.start_soon(owner.value.resolve)
        await asyncio.sleep(0)
        released.set()

    assert owner.value.status == Ready("live-0")
    owner.abandoned = 99
    assert owner.value.status == Ready("live-0"), "a cell only the abandoned load read is not a dependency"
    owner.live = 5
    assert owner.value.status == Pending(Ready("live-0")), "a cell the live load read still is one"


class _Checkpointed(Reactive):
    """A loader whose first attempt parks at a checkpoint until something releases it."""

    def __init__(self) -> None:
        self.attempts = 0
        self.finished: list[int] = []
        self.released = asyncio.Event()

    @resource
    async def value(self) -> str:
        self.attempts += 1
        attempt = self.attempts
        if attempt == 1:
            await self.released.wait()
        self.finished.append(attempt)
        return f"attempt-{attempt}"


def _generation_statuses(ledger: EventLedger) -> list[str]:
    return [event.status for event in ledger.events if isinstance(event, ResourceEventSnapshot)]


async def test_an_installed_scope_abandons_a_superseded_load() -> None:
    """A host cancellation scope stops an obsolete loader before it returns."""
    owner = _Checkpointed()
    ledger = EventLedger()
    with observe_events(ledger):
        with abandon_superseded_loads(anyio.CancelScope):
            async with anyio.create_task_group() as tasks:
                tasks.start_soon(owner.value.resolve)
                await asyncio.sleep(0)
                owner.value.invalidate()
                tasks.start_soon(owner.value.resolve)

        assert owner.value.status == Ready("attempt-2")
        assert owner.attempts == 2
        assert owner.finished == [2], "the superseded loader never resumed past its checkpoint"
        assert not owner.released.is_set(), "nothing had to release it, which is the point"
        statuses = _generation_statuses(ledger)
        assert statuses.count("abandoned") == 1
        assert "superseded" not in statuses
        assert statuses[-1] == "ready"


async def test_a_superseded_load_runs_to_completion_without_an_installed_scope() -> None:
    """Without a cancellation scope, the obsolete loader finishes but its result is ignored."""
    owner = _Checkpointed()
    ledger = EventLedger()
    with observe_events(ledger):
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(owner.value.resolve)
            await asyncio.sleep(0)
            owner.value.invalidate()
            tasks.start_soon(owner.value.resolve)
            await asyncio.sleep(0)
            owner.released.set()

        assert owner.value.status == Ready("attempt-2")
        assert owner.finished == [2, 1], "the abandoned loader ran on and finished after the live one"
        statuses = _generation_statuses(ledger)
        assert statuses.count("superseded") == 1
        assert "abandoned" not in statuses


async def test_replacing_a_resource_abandons_the_load_it_supersedes() -> None:
    """Replacing a value also cancels its obsolete load when a scope is installed."""
    owner = _Checkpointed()

    with abandon_superseded_loads(anyio.CancelScope):
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(owner.value.resolve)
            await asyncio.sleep(0)
            owner.value.replace("authoritative")

    assert owner.value.status == Ready("authoritative")
    assert owner.finished == []


async def test_an_installed_scope_does_not_swallow_a_cancellation_from_outside() -> None:
    """The load scope must let the caller's cancellation reach the caller."""
    attempts = 0

    class Retryable(Reactive):
        @resource
        async def value(self) -> str:
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                await anyio.sleep_forever()
            return "ready"

    owner = Retryable()

    with abandon_superseded_loads(anyio.CancelScope):
        with anyio.move_on_after(0.01):
            await owner.value

        assert isinstance(owner.value.status, Pending)
        assert await owner.value == "ready"

    assert attempts == 2


async def test_standalone_resource_notifies_readers_without_an_owner_callback() -> None:
    source = Source()

    async def load() -> str:
        return source.key

    value = Resource(source, load, name="standalone")
    with observe_reads() as observation:
        assert value.status == Pending()
    seen = []
    subscriptions = Subscriptions(seen.append)
    subscriptions.stage(observation.addresses())
    subscriptions.commit()

    assert await value == "first"
    assert seen == [value.address]
    assert source.invalidations == 0
    assert not observation.current()
    subscriptions.close()


async def test_loader_self_read_is_only_tracked_by_nested_observers() -> None:
    class Model(Reactive):
        @resource
        async def value(self) -> int:
            assert self.value.pending
            with observe_reads() as nested:
                assert self.value.pending
            assert nested.addresses() == (self.value.address,)
            assert self.value.pending
            return 42

    model = Model()
    assert await model.value.resolve() == Ready(42)
    assert model.value.status == Ready(42)


async def test_resource_reuses_equal_computed_values_across_read_views() -> None:
    class Parity(Reactive):
        count = state(1)

        @computed
        def odd(self) -> bool:
            return self.count % 2 == 1

        @resource
        async def label(self) -> str:
            return "odd" if self.odd else "even"

    model = Parity()
    assert await model.label == "odd"
    with transaction():
        assert model.label.status == Ready("odd")
    model.count = 3
    assert model.label.status == Ready("odd")
    model.count = 4
    assert model.label.pending


async def test_superseded_child_leaves_awaiting_parent_retryable() -> None:
    started = asyncio.Event()
    release = asyncio.Event()

    class Model(Reactive):
        key = state(1)

        @resource
        async def child(self) -> int:
            key = self.key
            started.set()
            await release.wait()
            return key

        @resource
        async def parent(self) -> int:
            return await self.child * 2

    model = Model()
    async with anyio.create_task_group() as tasks:
        tasks.start_soon(model.parent.resolve)
        await started.wait()
        model.key = 2
        release.set()
    assert model.parent.status == Pending()
    assert await model.parent == 4


@pytest.mark.parametrize("replace", [False, True])
async def test_joiner_observes_supersession_without_waiting_for_the_old_loader(replace: bool) -> None:
    owner = _Checkpointed()
    results = []

    async def join() -> None:
        results.append(await owner.value.resolve())

    async with anyio.create_task_group() as tasks:
        tasks.start_soon(owner.value.resolve)
        await anyio.wait_all_tasks_blocked()
        tasks.start_soon(join)
        await anyio.wait_all_tasks_blocked()
        if replace:
            owner.value.replace("edited")
        else:
            owner.value.invalidate()
        await anyio.wait_all_tasks_blocked()
        assert results == [Ready("edited") if replace else Pending()]
        assert owner.attempts == 1
        owner.released.set()


async def test_joiner_takes_over_when_the_owner_is_cancelled() -> None:
    owner = _Checkpointed()
    results = []
    scope = anyio.CancelScope()

    async def start() -> None:
        with scope:
            await owner.value

    async def join() -> None:
        results.append(await owner.value)

    with anyio.fail_after(2):
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(start)
            await anyio.wait_all_tasks_blocked()
            tasks.start_soon(join)
            await anyio.wait_all_tasks_blocked()
            scope.cancel()
    assert results == ["attempt-2"]
    assert owner.finished == [2]
