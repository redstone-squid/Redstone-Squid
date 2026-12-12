"""Public service run observations survive remounts without retaining unobserved failures."""

import gc
import weakref
from typing import override

import anyio
import pytest
from anyio.abc import TaskStatus

from squid_ui.runtime import ManagedService, ServiceOwner, ServiceRunStatus, UIExecutionHost


@pytest.mark.parametrize("fail", [False, True])
async def test_run_outcome_survives_owner_shutdown_and_remount(fail: bool) -> None:
    class Finite(ManagedService):
        @override
        async def run(self, *, task_status: TaskStatus[None]) -> None:
            task_status.started()
            if fail:
                raise ValueError("run failed")

    async def report(error: Exception) -> None:
        pass

    async with anyio.create_task_group() as tasks:
        host = UIExecutionHost()
        await tasks.start(host.run)
        owner = ServiceOwner()
        service = owner.own(Finite())
        initial_run = service.current_run
        assert initial_run is None
        owner.activate(host, on_error=report)
        first = service.current_run
        assert first is not None
        initial_status = first.status
        assert initial_status is ServiceRunStatus.STARTING
        for _ in range(2):
            if fail:
                with pytest.raises(ExceptionGroup) as result:
                    await first.wait()
                assert result.value is first.error
                assert first.status is ServiceRunStatus.FAILED
            else:
                await first.wait()
                await first.wait_ready()
                assert first.status is ServiceRunStatus.COMPLETED
        owner.cancel()
        if fail:
            with pytest.raises(ExceptionGroup):
                await owner.wait()
        else:
            await owner.wait()
        assert service.current_run is None
        owner.activate(host, on_error=report)
        assert service.current_run is not first
        assert first.status is (ServiceRunStatus.FAILED if fail else ServiceRunStatus.COMPLETED)
        owner.cancel()
        await owner.wait()
        await host.close()


async def test_completed_owner_wait_releases_failed_run_locals() -> None:
    class Resource:
        pass

    references: list[weakref.ReferenceType[Resource]] = []

    class Broken(ManagedService):
        @override
        async def run(self, *, task_status: TaskStatus[None]) -> None:
            resource = Resource()
            # Retaining the failed run's traceback would retain this local after shutdown.
            references.append(weakref.ref(resource))
            raise ValueError("setup failed")

    async def report(error: Exception) -> None:
        pass

    service = None
    async with anyio.create_task_group() as tasks:
        host = UIExecutionHost()
        await tasks.start(host.run)
        owner = ServiceOwner()
        service = owner.own(Broken())
        owner.activate(host, on_error=report)
        with pytest.raises(ExceptionGroup):
            await owner.wait_ready()
        owner.cancel()
        with pytest.raises(ExceptionGroup):
            await owner.wait()
        await host.close()
    gc.collect()
    assert service is not None
    assert service.current_run is None
    assert references[0]() is None


async def test_run_rejects_self_waits_before_completion() -> None:
    class SelfObserving(ManagedService):
        @override
        async def run(self, *, task_status: TaskStatus[None]) -> None:
            current = self.current_run
            assert current is not None
            with pytest.raises(RuntimeError, match="own readiness"):
                await current.wait_ready()
            task_status.started()
            await current.wait_ready()
            with pytest.raises(RuntimeError, match="own shutdown"):
                await current

    with anyio.fail_after(5):
        async with anyio.create_task_group() as tasks:
            host = UIExecutionHost()
            await tasks.start(host.run)
            owner = ServiceOwner()
            service = owner.own(SelfObserving())
            owner.activate(host)
            current = service.current_run
            assert current is not None
            await current
            assert current.status is ServiceRunStatus.COMPLETED
            owner.cancel()
            await owner.wait()
            await host.close()


async def test_cancellation_cannot_depend_on_the_same_owner() -> None:
    release = anyio.Event()

    class Held(ManagedService):
        @override
        async def run(self, *, task_status: TaskStatus[None]) -> None:
            task_status.started()
            await release.wait()

    async with anyio.create_task_group() as tasks:
        host = UIExecutionHost()
        await tasks.start(host.run)
        owner = ServiceOwner()
        owner.own(Held())
        owner.activate(host)
        await owner.wait_ready()
        try:
            with pytest.raises(ValueError, match="cannot wait for itself"):
                owner.cancel(after=(owner,))
            assert owner.active
            owner.cancel()
            await owner.wait()
        finally:
            release.set()
            await host.close()


@pytest.mark.parametrize("length", [2, 3])
async def test_cancellation_rejects_transitive_cycles_without_deactivating_the_owner(length: int) -> None:
    release = anyio.Event()

    class Held(ManagedService):
        @override
        async def run(self, *, task_status: TaskStatus[None]) -> None:
            task_status.started()
            await release.wait()

    async with anyio.create_task_group() as tasks:
        host = UIExecutionHost()
        await tasks.start(host.run)
        owners = [ServiceOwner() for _ in range(length)]
        for owner in owners:
            owner.own(Held())
            owner.activate(host)
            await owner.wait_ready()
        try:
            for index in range(length - 1):
                owners[index].cancel(after=(owners[index + 1],))
            with pytest.raises(ValueError, match="cannot wait for itself"):
                owners[-1].cancel(after=(owners[0],))
            assert owners[-1].active
            owners[-1].cancel()
            with anyio.fail_after(2):
                for owner in owners:
                    await owner.wait()
        finally:
            release.set()
            await host.close()
