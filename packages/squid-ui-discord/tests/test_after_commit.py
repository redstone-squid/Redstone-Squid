"""Operations registered by an action start only after its UI transaction commits.

The execution host owns their lifetime after dispatch, while history records the state change
that caused them. Undo and redo must not run those operations again.
"""

import asyncio
from collections.abc import Awaitable, Callable
from typing import override

import anyio
import pytest

from squid_reactivity.operations import Failed
from squid_ui import ActionEvent, Component, DocumentLike, state
from squid_ui.ext.discord import Everyone, MessageRoot
from squid_ui.ext.discord.primitives import Button, Row, Text
from squid_ui.ext.discord.target_types import ComponentsV2Target
from squid_ui.ext.discord.testing import delivered_to, interaction_harness, message_harness, press_label
from squid_ui.runtime import (
    ActionDiscardedError,
    Discarded,
    PostCommitOperation,
    UIExecutionHost,
    history,
)


class Panel(Component[ComponentsV2Target]):
    value: int = state(0)
    history = history()

    def __init__(self, handler: Callable[[Panel, ActionEvent], Awaitable[None]]) -> None:
        self._handler = handler

    @override
    def render(self) -> DocumentLike[ComponentsV2Target]:
        return [Text(str(self.value)), Row((Button(label="Save", key="save", on_click=self.save),))]

    async def save(self, event: ActionEvent) -> None:
        await self._handler(self, event)


async def mount(handler: Callable[[Panel, ActionEvent], Awaitable[None]]) -> tuple[Panel, MessageRoot]:
    panel = Panel(handler)
    root = MessageRoot(panel, access=Everyone())
    await root.send(delivered_to(message_harness()))
    return panel, root


async def test_continuation_can_dispatch_another_action_on_the_same_root() -> None:
    calls = 0

    async def again() -> None:
        assert not root._actions.lock.locked()
        await press_label(root, "Save", interaction_harness())

    async def handler(panel: Panel, event: ActionEvent) -> None:
        nonlocal calls
        calls += 1
        if calls == 1:
            event.on_success(again)
        else:
            panel.value = 1

    panel, root = await mount(handler)
    with anyio.fail_after(1):
        await press_label(root, "Save", interaction_harness())
    assert calls == 2
    assert panel.value == 1
    await root.finish()


@pytest.mark.parametrize("cancel", [False, True])
async def test_rollback_discards_work_and_settles_its_handle(cancel: bool) -> None:
    handles: list[PostCommitOperation[None]] = []
    requested = asyncio.Event()
    ran: list[bool] = []
    scope = anyio.CancelScope()

    async def callback() -> None:
        ran.append(True)

    async def handler(panel: Panel, event: ActionEvent) -> None:
        panel.value = 1
        handles.append(event.on_success(callback))
        requested.set()
        if cancel:
            await anyio.sleep_forever()
        raise ValueError("handler failed")

    panel, root = await mount(handler)

    async def dispatch() -> None:
        with scope:
            await press_label(root, "Save", interaction_harness())

    async with anyio.create_task_group() as tasks:
        tasks.start_soon(dispatch)
        await requested.wait()
        if cancel:
            scope.cancel()
    assert panel.value == 0
    assert ran == []
    assert isinstance(handles[0].status, Discarded)
    assert handles[0].context is None
    with pytest.raises(ActionDiscardedError, match="rolled back"):
        await handles[0].wait()
    await root.finish()


async def test_failure_preserves_commit_and_does_not_skip_other_operations() -> None:
    handles: list[PostCommitOperation[None]] = []
    observed: list[int] = []
    failure = ValueError("operation failed")

    async def handler(panel: Panel, event: ActionEvent) -> None:
        panel.value = 1

        async def fail() -> None:
            raise failure

        async def succeed() -> None:
            observed.append(panel.value)

        handles.extend((event.on_success(fail), event.on_success(succeed)))

    panel, root = await mount(handler)
    with pytest.raises(ValueError, match="operation failed"):
        await press_label(root, "Save", interaction_harness())
    assert panel.value == 1
    assert observed == [1]
    assert isinstance(handles[0].status, Failed)
    for _ in range(2):
        with pytest.raises(ValueError) as caught:
            await handles[0].wait()
        assert caught.value is failure
    await root.finish()


async def test_host_close_drains_accepted_operations() -> None:
    entered, release, closed = asyncio.Event(), asyncio.Event(), asyncio.Event()
    handles: list[PostCommitOperation[None]] = []

    async def handler(panel: Panel, event: ActionEvent) -> None:
        async def callback() -> None:
            entered.set()
            await release.wait()

        handles.append(event.on_success(callback))

    async with anyio.create_task_group() as tasks:
        host = UIExecutionHost()
        await tasks.start(host.run)
        root = MessageRoot(Panel(handler), access=Everyone(), execution_host=host)
        await root.send(delivered_to(message_harness()))

        async def close() -> None:
            await host.close()
            closed.set()

        tasks.start_soon(root.dispatch, "save", interaction_harness(), None)
        await entered.wait()
        await root.finish(wait=False)
        tasks.start_soon(close)
        await anyio.lowlevel.checkpoint()
        try:
            assert not closed.is_set()
        finally:
            release.set()
        await closed.wait()
        await handles[0].wait()
        await root.wait()
