"""Services start on commit and finish cleaning up when their owner removes them."""

import asyncio
from collections.abc import AsyncGenerator
from contextlib import AsyncExitStack, ExitStack, asynccontextmanager
from typing import override

import anyio
import pytest
from anyio.abc import TaskGroup, TaskStatus

import squid_ui as ui
from squid_ui import Component, DocumentLike, Reactive, state
from squid_ui.ext.discord.primitives import Text
from squid_ui.ext.discord.target_types import ComponentsV2Target
from squid_ui.runtime import (
    ComponentRuntime,
    ContextKey,
    ManagedService,
    ServiceOwner,
    UIExecutionHost,
)


@asynccontextmanager
async def running_host() -> AsyncGenerator[UIExecutionHost]:
    """Run and drain a real execution host under a timeout so lifecycle deadlocks fail the test."""
    with anyio.fail_after(5):
        async with anyio.create_task_group() as tasks:
            host = UIExecutionHost()
            await tasks.start(host.run)
            try:
                yield host
            finally:
                await host.close()


@pytest.fixture
def owner() -> ServiceOwner:
    return ServiceOwner()


class Recorder(ManagedService):
    """Record worker cancellation, asynchronous cleanup, and subscription release in order.

    Setup and cleanup are overridable so individual tests can block or fail at precise
    lifecycle boundaries.
    """

    def __init__(self) -> None:
        self.events: list[str] = []
        self.task_groups: list[TaskGroup] = []
        self.stopped = asyncio.Event()

    @override
    async def run(self, *, task_status: TaskStatus[None]) -> None:
        self.events.append("activate")
        with ExitStack() as cleanup:
            cleanup.callback(self.events.append, "unsubscribe")
            try:
                async with anyio.create_task_group() as tasks:
                    self.task_groups.append(tasks)
                    await tasks.start(self.worker)
                    await self.setup()
                    task_status.started()
                    await anyio.sleep_forever()
            finally:
                # Cleanup must cross an await even after the service's scope was cancelled.
                with anyio.CancelScope(shield=True):
                    await self.cleanup()

    async def setup(self) -> None:
        pass

    async def cleanup(self) -> None:
        await anyio.sleep(0)
        self.events.append("cleanup")
        self.stopped.set()

    async def worker(self, *, task_status: TaskStatus[None]) -> None:
        try:
            self.events.append("work")
            task_status.started()
            await anyio.sleep_forever()
        finally:
            self.events.append("cancel")


async def test_remount_uses_fresh_run_and_waits_for_previous_cleanup() -> None:
    async with running_host() as host:
        entered = asyncio.Event()
        release = asyncio.Event()

        class Slow(Recorder):
            @override
            async def cleanup(self) -> None:
                entered.set()
                await release.wait()
                await super().cleanup()

        owner = ServiceOwner()
        service = owner.own(Slow())
        owner.activate(host)
        await owner.wait_ready()
        owner.cancel()
        owner.activate(host)
        await entered.wait()
        # An intermediate activation cancelled before startup must still wait for the
        # first one's cleanup; a third activation cannot overtake either of them.
        owner.cancel()
        owner.activate(host)
        await anyio.sleep(0)
        assert len(service.task_groups) == 1
        release.set()
        await owner.wait_ready()
        assert len(service.task_groups) == 2
        assert service.task_groups[0] is not service.task_groups[1]
        with pytest.raises(RuntimeError, match="not active"):
            service.task_groups[0].start_soon(anyio.sleep_forever)
        owner.cancel()
        await owner.wait()


async def test_partial_activation_failure_and_cleanup_failures_all_settle() -> None:
    async with running_host() as host:
        events: list[str] = []
        reported = asyncio.Event()

        async def report(error: Exception) -> None:
            assert isinstance(error, ExceptionGroup)
            reported.set()

        def fail_cleanup() -> None:
            events.append("broken cleanup")
            raise ValueError("cleanup failed")

        class Broken(ManagedService):
            @override
            async def run(self, *, task_status: TaskStatus[None]) -> None:
                with ExitStack() as cleanup:
                    cleanup.callback(events.append, "last cleanup")
                    cleanup.callback(fail_cleanup)
                    raise ValueError("setup failed")

        owner = ServiceOwner()
        owner.own(Broken())
        good = owner.own(Recorder())
        owner.activate(host, on_error=report)
        await reported.wait()
        owner.cancel()
        with pytest.raises(ExceptionGroup):
            await owner.wait()
        assert events == ["broken cleanup", "last cleanup"]
        assert good.stopped.is_set() or not good.events
        await owner.wait()


async def test_task_failure_cancels_siblings_and_reports_after_cleanup() -> None:
    async with running_host() as host:
        trigger = asyncio.Event()
        reported = asyncio.Event()
        service = Recorder()

        async def broken() -> None:
            await trigger.wait()
            raise ValueError("worker failed")

        async def report(error: Exception) -> None:
            assert service.stopped.is_set()
            reported.set()

        owner = ServiceOwner()
        owner.own(service)
        owner.activate(host, on_error=report)
        await owner.wait_ready()
        service.task_groups[0].start_soon(broken)
        trigger.set()
        await reported.wait()
        assert service.events[-3:] == ["cancel", "cleanup", "unsubscribe"]


async def test_host_cancellation_waits_for_async_cleanup() -> None:
    owner = ServiceOwner()
    service = owner.own(Recorder())
    with anyio.fail_after(5):
        async with anyio.create_task_group() as tasks:
            host = UIExecutionHost()
            await tasks.start(host.run)
            owner.activate(host)
            await owner.wait_ready()
            tasks.cancel_scope.cancel()
    assert service.events[-3:] == ["cancel", "cleanup", "unsubscribe"]


KEY = ContextKey[Recorder]("service")


class Consumer(Component[ComponentsV2Target]):
    def __init__(self) -> None:
        self.borrowed: Recorder | None = None

    @override
    def render(self) -> Text:
        self.borrowed = ui.use(KEY)
        return Text("consumer")


class Panel(Component[ComponentsV2Target]):
    visible: bool = state(True)

    def __init__(self, borrowed: Recorder | None = None) -> None:
        self.service = borrowed if borrowed is not None else self.own(Recorder())
        self.child = Consumer()

    @override
    def render(self) -> DocumentLike[ComponentsV2Target]:
        ui.provide(KEY, self.service)
        return self.child.keyed("child") if self.visible else Text("empty")


class OwnedPanel(Component[ComponentsV2Target]):
    def __init__(self, service: Recorder) -> None:
        self.service = self.own(service)

    @override
    def render(self) -> Text:
        return Text("owned")


async def test_injected_service_renders_before_readiness_and_publishes_ready_state() -> None:
    async with running_host() as host:
        release = asyncio.Event()

        class Status(Reactive):
            ready: bool = state(False)

        class Loading(Recorder):
            def __init__(self) -> None:
                super().__init__()
                self.status = Status()

            @override
            async def setup(self) -> None:
                await release.wait()
                self.status.ready = True

        key = ContextKey[Loading]("loading-service")
        rendered: list[bool] = []

        class Reader(Component[ComponentsV2Target]):
            @override
            def render(self) -> Text:
                ready = ui.use(key).status.ready
                rendered.append(ready)
                return Text("ready" if ready else "loading")

        class Owner(Component[ComponentsV2Target]):
            def __init__(self) -> None:
                self.service = self.own(Loading())
                self.reader = Reader()

            @override
            def render(self) -> DocumentLike[ComponentsV2Target]:
                ui.provide(key, self.service)
                return self.reader.keyed("reader")

        panel = Owner()
        runtime = ComponentRuntime(panel, execution_host=host)
        tree_render = runtime.prepare()
        tree = tree_render.tree
        assert rendered == [False]
        assert not panel.service.events
        with ExitStack() as subscriptions:
            for address in tree.observations:
                subscriptions.callback(address.subscribe(runtime.invalidate_address))
            runtime.commit(tree_render)
            release.set()
            await runtime.wait_services_ready()
            assert runtime.dirty
            runtime.commit(runtime.prepare())
            assert rendered == [False, True]
        runtime.finish()
        await runtime.wait_services()


async def test_cancellation_during_async_acquisition_still_releases_resource() -> None:
    async with running_host() as host:
        entering, release, exited = asyncio.Event(), asyncio.Event(), asyncio.Event()

        @asynccontextmanager
        async def resource() -> AsyncGenerator[None]:
            # Simulate an acquisition that completes despite owner cancellation.
            with anyio.CancelScope(shield=True):
                entering.set()
                await release.wait()
            try:
                yield
            finally:
                with anyio.CancelScope(shield=True):
                    await anyio.sleep(0)
                    exited.set()

        class Acquiring(ManagedService):
            @override
            async def run(self, *, task_status: TaskStatus[None]) -> None:
                async with resource():
                    task_status.started()
                    await anyio.sleep_forever()

        owner = ServiceOwner()
        owner.own(Acquiring())
        owner.activate(host)
        await entering.wait()
        owner.cancel()
        release.set()
        await owner.wait()
        assert exited.is_set()
        with pytest.raises(RuntimeError, match="not active"):
            await owner.wait_ready()


async def test_failed_mount_hook_cannot_leave_owned_work_running() -> None:
    async with running_host() as host:

        class Broken(Panel):
            @override
            def on_mount(self) -> None:
                raise ValueError("mount failed")

        panel = Broken()
        runtime = ComponentRuntime(panel, execution_host=host)
        errors = runtime.commit(runtime.prepare())
        assert errors is not None
        assert len(errors.exceptions) == 1
        assert isinstance(errors.exceptions[0], ValueError)
        await runtime.wait_services()
        assert not panel.service.events
        runtime.finish()


async def test_readiness_observes_failure_without_waiting_for_earlier_setup() -> None:
    async with running_host() as host:
        pending = asyncio.Event()
        release = asyncio.Event()
        stopped = asyncio.Event()

        class Pending(ManagedService):
            @override
            async def run(self, *, task_status: TaskStatus[None]) -> None:
                try:
                    pending.set()
                    await release.wait()
                    task_status.started()
                    await anyio.sleep_forever()
                finally:
                    stopped.set()

        class Broken(ManagedService):
            @override
            async def run(self, *, task_status: TaskStatus[None]) -> None:
                await pending.wait()
                raise ValueError("later setup failed")

        owner = ServiceOwner()
        owner.own(Pending())
        owner.own(Broken())
        owner.activate(host)
        with pytest.raises(ExceptionGroup, match="unhandled errors") as failure:
            await owner.wait_ready()
        assert failure.value.subgroup(ValueError) is not None
        assert not stopped.is_set()
        release.set()
        owner.cancel()
        with pytest.raises(ExceptionGroup):
            await owner.wait()
        assert stopped.is_set()


async def test_cancelling_readiness_wait_does_not_cancel_services() -> None:
    async with running_host() as host:
        entered, release = asyncio.Event(), asyncio.Event()

        class Pending(Recorder):
            @override
            async def setup(self) -> None:
                await super().setup()
                entered.set()
                await release.wait()

        owner = ServiceOwner()
        service = owner.own(Pending())
        owner.activate(host)
        async with anyio.create_task_group() as observers:
            observers.start_soon(owner.wait_ready)
            await entered.wait()
            observers.cancel_scope.cancel()
        assert not service.stopped.is_set()
        release.set()
        await owner.wait_ready()
        owner.cancel()
        await owner.wait()


async def test_async_exit_stack_attempts_remaining_cleanup_after_failure() -> None:
    async with running_host() as host:
        events: list[str] = []

        async def cleanup(label: str, *, fail: bool = False) -> None:
            await anyio.sleep(0)
            events.append(label)
            if fail:
                raise ValueError("cleanup failed")

        class Resources(ManagedService):
            @override
            async def run(self, *, task_status: TaskStatus[None]) -> None:
                stack = AsyncExitStack()
                async with stack:
                    stack.push_async_callback(cleanup, "last")
                    stack.push_async_callback(cleanup, "broken", fail=True)
                    try:
                        task_status.started()
                        await anyio.sleep_forever()
                    finally:
                        with anyio.CancelScope(shield=True):
                            await stack.aclose()

        owner = ServiceOwner()
        owner.own(Resources())
        owner.activate(host)
        await owner.wait_ready()
        owner.cancel()
        with pytest.raises(ExceptionGroup):
            await owner.wait()
        assert events == ["broken", "last"]


async def test_cancelling_shutdown_wait_does_not_interrupt_cleanup(owner: ServiceOwner) -> None:
    async with running_host() as host:
        entered, release = asyncio.Event(), asyncio.Event()

        class Slow(Recorder):
            @override
            async def cleanup(self) -> None:
                entered.set()
                await release.wait()
                await super().cleanup()

        service = owner.own(Slow())
        owner.activate(host)
        await owner.wait_ready()
        owner.cancel()
        await entered.wait()
        async with anyio.create_task_group() as observers:
            observers.start_soon(owner.wait)
            await anyio.lowlevel.checkpoint()
            observers.cancel_scope.cancel()
        assert not service.stopped.is_set()
        release.set()
        await owner.wait()
        assert service.events[-3:] == ["cancel", "cleanup", "unsubscribe"]


async def test_shared_placements_keep_one_service_until_the_last_removal() -> None:
    async with running_host() as host:
        child = OwnedPanel(Recorder())

        class Shared(Component[ComponentsV2Target]):
            placements: tuple[str, ...] = state(("left", "right"))

            @override
            def render(self) -> DocumentLike[ComponentsV2Target]:
                return tuple(child.keyed(key) for key in self.placements)

        root = Shared()
        runtime = ComponentRuntime(root, execution_host=host)
        runtime.discard(runtime.prepare())
        assert child.service.events == []
        runtime.commit(runtime.prepare())
        await runtime.wait_services_ready()
        root.placements = ("right",)
        runtime.commit(runtime.prepare())
        await runtime.wait_services()
        assert child.service.events == ["activate", "work"]
        root.placements = ()
        runtime.discard(runtime.prepare())
        assert not child.service.stopped.is_set()
        runtime.commit(runtime.prepare())
        await runtime.wait_services()
        assert child.service.events == ["activate", "work", "cancel", "cleanup", "unsubscribe"]
        runtime.finish()
        await runtime.wait_services()


async def test_shared_services_with_opposite_ancestry_still_drain() -> None:
    depth = ContextKey[int]("depth")

    class Shared(Component[ComponentsV2Target]):
        peer: Shared

        def __init__(self) -> None:
            self.service = self.own(Recorder())

        @override
        def render(self) -> DocumentLike[ComponentsV2Target]:
            if ui.use(depth, default=0):
                return Text("leaf")
            ui.provide(depth, 1)
            return self.peer.keyed("nested")

    left, right = Shared(), Shared()
    left.peer, right.peer = right, left

    class Root(Component[ComponentsV2Target]):
        @override
        def render(self) -> DocumentLike[ComponentsV2Target]:
            return left.keyed("left"), right.keyed("right")

    async with running_host() as host:
        runtime = ComponentRuntime(Root(), execution_host=host)
        runtime.commit(runtime.prepare())
        await runtime.wait_services_ready()
        try:
            runtime.finish()
            with anyio.fail_after(2):
                await runtime.wait_services()
            assert runtime.components == {}
            assert left.service.stopped.is_set() and right.service.stopped.is_set()
        finally:
            # Release either worker if a regression prevents the runtime from cancelling it.
            for service in (left.service, right.service):
                for tasks in service.task_groups:
                    tasks.cancel_scope.cancel()
