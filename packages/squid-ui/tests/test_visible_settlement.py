"""A frontend can settle a committed tree without any transport or scene renderer."""

import asyncio
from typing import override

import anyio
import pytest

import squid_ui as ui
from squid_reactivity.operations import OperationDefinition, PreparedRead, ProgressReporter, Succeeded
from squid_reactivity.resources import Ready
from squid_ui.runtime import ComponentRuntime
from squid_ui.runtime.loading import prepare_delivery_reads


class Details(ui.Component):
    @ui.resource
    async def title(self) -> str:
        return "Title"

    @ui.resource
    async def body(self) -> str:
        return "Body"

    @override
    def render(self) -> ui.LayoutNode:
        if isinstance(self.title.status, Ready):
            return ui.paragraph(str(self.body.status))
        return ui.paragraph("Loading")


async def test_settlement_follows_resources_revealed_by_each_commit(monkeypatch: pytest.MonkeyPatch) -> None:
    # A final redraw that exhausts the budget can still finish the chain.
    monkeypatch.setattr("squid_ui.runtime.owner.MAX_LOAD_PASSES", 2)
    panel = Details()
    runtime = ComponentRuntime(panel)
    runtime.commit(await runtime.load())
    updates = 0

    async def redraw() -> bool:
        nonlocal updates
        updates += 1
        runtime.commit(await runtime.load())
        return True

    assert not await runtime.settle_visible(writable=lambda: False, redraw=redraw)
    assert panel.title.pending
    assert updates == 0
    assert await runtime.settle_visible(writable=lambda: True, redraw=redraw)
    assert updates == 2
    assert panel.body.status == Ready("Body")
    assert not runtime.dirty
    runtime.finish()


@pytest.mark.parametrize("writable", [True, False])
async def test_lost_delivery_does_not_cancel_requested_work(writable: bool) -> None:
    resume = asyncio.Event()
    updates = 0

    async def publish(progress: ProgressReporter[str]) -> int:
        progress.report("publishing")
        if writable:
            await resume.wait()
        return 42

    execution = OperationDefinition(publish, name="publish", initial="starting").start()

    class Panel(ui.Component):
        @override
        def render(self) -> ui.LayoutNode:
            return ui.paragraph(str(execution.status))

    runtime = ComponentRuntime(Panel())
    runtime.commit(await runtime.load())

    async def redraw() -> bool:
        nonlocal updates
        updates += 1
        assert execution.pending
        resume.set()
        return False

    with anyio.fail_after(2):
        assert not await runtime.settle_visible(writable=lambda: writable, redraw=redraw)
    assert updates == int(writable)
    assert execution.status == Succeeded(42)
    assert runtime.dirty
    runtime.finish()


async def test_failed_delivery_releases_prepared_read_and_preserves_error() -> None:
    started = asyncio.Event()
    attempts = 0

    async def load() -> str:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            started.set()
            await anyio.sleep_forever()
        return "retried"

    read = PreparedRead(load)

    async def consume(progress: ProgressReporter[None]) -> str:
        return await read()

    execution = OperationDefinition(consume, name="read", initial=None).start(preparation=read)
    with anyio.fail_after(2), pytest.raises(ValueError, match="delivery failed"):
        async with prepare_delivery_reads((execution,)):
            await started.wait()
            assert execution.pending
            message = "delivery failed"
            raise ValueError(message)
    assert await execution == "retried"
    assert attempts == 2
