import asyncio

import anyio
import pytest

from squid_reactivity import Reactive, observe_reads, state, transaction
from squid_reactivity.resources import (
    Pending,
    Ready,
    Resource,
    resource,
)
from squid_reactivity.subscriptions import Subscriptions
from squid_reactivity.topics import LocalTopicBus, watch


class Source(Reactive):
    key = state("first")

    def __init__(self) -> None:
        self.invalidations = 0

    def invalidate(self) -> None:
        self.invalidations += 1

    @resource
    async def value(self) -> str:
        return self.key.upper()


async def test_resource_tracks_state_and_repends_after_a_source_moves() -> None:
    source = Source()

    assert await source.value.reload() == Ready("FIRST")
    source.key = "second"

    assert source.value.status == Pending(Ready("FIRST"))
    assert await source.value.reload() == Ready("SECOND")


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


async def test_resource_replace_joins_the_transaction() -> None:
    source = Source()
    await source.value.reload()

    with pytest.raises(RuntimeError), transaction():
        source.value.replace("EDITED")
        assert source.value.value == "EDITED"
        raise RuntimeError("abort")

    assert source.value.value == "FIRST"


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
