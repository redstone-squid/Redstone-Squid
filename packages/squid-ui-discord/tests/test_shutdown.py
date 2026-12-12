"""Message-root shutdown continues after the requesting task is cancelled.

Once shutdown is accepted, UIExecutionHost owns cleanup. Callers can wait for the same
completion result, including callback failures; cancelling a waiter must not stop cleanup.
"""

import asyncio
from typing import override

import anyio
import pytest

from squid_ui import Component
from squid_ui.ext.discord import CloseReason, Everyone, MessageRoot, SessionManager
from squid_ui.ext.discord.primitives import Text
from squid_ui.ext.discord.sessions import Opened
from squid_ui.ext.discord.target_types import ComponentsV2Target
from squid_ui.ext.discord.testing import delivered_to, message_harness
from squid_ui.runtime import UIExecutionHost


class Panel(Component[ComponentsV2Target]):
    @override
    def render(self) -> Text:
        return Text("panel")


async def test_cancel_before_acceptance_leaves_panel_open() -> None:
    root = MessageRoot(Panel(), access=Everyone())
    # Hold closure before acceptance so cancellation cannot race a completed shutdown.
    await root._presenter.lock.acquire()
    try:
        with anyio.move_on_after(0):
            await root.finish(wait=False, reason=CloseReason.TIMEOUT)
        assert not root.finished
        initial_close_reason = root.close_reason
        assert initial_close_reason is None
    finally:
        root._presenter.lock.release()
    await root.finish()
    assert root.close_reason is CloseReason.CLOSED


async def test_callbacks_all_run_and_every_waiter_observes_same_failure() -> None:
    root = MessageRoot(Panel(), access=Everyone())
    events: list[str] = []

    async def broken(_root: MessageRoot) -> None:
        events.append("broken")
        raise ValueError("callback failed")

    async def remaining(_root: MessageRoot) -> None:
        events.append("remaining")

    root.on_finish(broken)
    root.on_finish(remaining)
    await root.finish(wait=False)
    failures: list[ExceptionGroup] = []

    async def observe() -> None:
        with pytest.raises(ExceptionGroup) as failure:
            await root.wait()
        failures.append(failure.value)

    async with anyio.create_task_group() as tasks:
        tasks.start_soon(observe)
        tasks.start_soon(observe)
    await observe()
    assert all(error is failures[0] for error in failures)
    assert root.close_reason is CloseReason.CLOSED
    assert failures[0].subgroup(ValueError) is not None
    assert events == ["broken", "remaining"]


async def test_host_close_drains_accepted_shutdown_before_returning() -> None:
    async with anyio.create_task_group() as tasks:
        host = UIExecutionHost()
        await tasks.start(host.run)
        root = MessageRoot(Panel(), access=Everyone(), execution_host=host)
        entered, release, closed = asyncio.Event(), asyncio.Event(), asyncio.Event()

        async def callback(_root: MessageRoot) -> None:
            entered.set()
            await release.wait()

        async def close_host() -> None:
            await host.close()
            closed.set()

        root.on_finish(callback)
        await root.finish(wait=False)
        await entered.wait()
        tasks.start_soon(close_host)
        await anyio.lowlevel.checkpoint()
        try:
            assert not closed.is_set()
        finally:
            release.set()
        await closed.wait()
        await root.wait()


async def test_parent_waits_for_child_that_was_already_closing() -> None:
    manager = SessionManager()
    root = MessageRoot(Panel(), access=Everyone())
    opened = await manager.open(root, delivered_to(message_harness()))
    assert isinstance(opened, Opened)
    child = MessageRoot(Panel(), access=Everyone())
    await opened.session.attach(child, delivered_to(message_harness()))
    entered, release = asyncio.Event(), asyncio.Event()
    events: list[str] = []

    async def child_callback(_root: MessageRoot) -> None:
        entered.set()
        await release.wait()
        with pytest.raises(RuntimeError, match="own completion"):
            await root.wait()
        events.append("child")

    async def parent_callback(_root: MessageRoot) -> None:
        events.append("parent")

    child.on_finish(child_callback)
    root.on_finish(parent_callback)
    await child.finish(wait=False)
    await entered.wait()
    await root.finish(wait=False)
    release.set()
    await root.wait()
    assert events == ["child", "parent"]


async def test_failed_child_cleanup_releases_parent_dependencies() -> None:
    manager = SessionManager()
    root = MessageRoot(Panel(), access=Everyone())
    opened = await manager.open(root, delivered_to(message_harness()))
    assert isinstance(opened, Opened)
    child = MessageRoot(Panel(), access=Everyone())
    await opened.session.attach(child, delivered_to(message_harness()))
    pause, release = asyncio.Event(), asyncio.Event()

    async def fail(_root: MessageRoot) -> None:
        pause.set()
        await release.wait()
        raise ValueError("child cleanup failed")

    child.on_finish(fail)
    with anyio.fail_after(3):
        await child.finish(wait=False)
        await pause.wait()
        assert child._lifetime in root._lifetime.children
        release.set()
        with pytest.raises(ExceptionGroup):
            await child.wait()

    assert child._lifetime not in root._lifetime.children
    await root.finish()
