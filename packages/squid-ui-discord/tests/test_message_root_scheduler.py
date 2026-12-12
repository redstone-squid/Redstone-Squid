"""Live-update scheduling and topic-following tests."""

import asyncio
from datetime import UTC, datetime, timedelta
from typing import override

import anyio

from squid_reactivity import Reactive, state, transaction
from squid_reactivity.topics import CellAddress, LocalTopicBus, TopicName
from squid_ui import Component
from squid_ui.ext.discord import Everyone, MessageRoot, PauseUpdates, delivery
from squid_ui.ext.discord import testing as sd
from squid_ui.ext.discord.messages.scheduler import MessageRootScheduler
from squid_ui.ext.discord.target_types import ComponentsV2Target
from squid_ui.ext.discord.testing import AsyncCallRecorder, delivered_to, interaction_harness, message_harness
from squid_ui.profiling import TraceLink


class Empty(Component[ComponentsV2Target]):
    @override
    def render(self):
        return []


async def test_publish_during_refresh_redelivers_without_overlap() -> None:
    scheduler = MessageRootScheduler()
    message_root = MessageRoot(Empty(), access=Everyone(), scheduler=scheduler)
    first_started = asyncio.Event()
    release = asyncio.Event()
    calls = 0
    running = False

    async def refresh(*, links: tuple[TraceLink, ...] = (), reuse_committed: bool = False) -> None:
        nonlocal calls, running
        assert not running
        running = True
        calls += 1
        if calls == 1:
            first_started.set()
            await release.wait()
        running = False

    message_root.refresh = refresh  # pyright: ignore[reportAttributeAccessIssue]  # a stub for the one `refresh(links=...)` call the scheduler makes  # pyrefly: ignore
    scheduler.schedule(message_root)

    async with anyio.create_task_group() as tasks:
        tasks.start_soon(scheduler.run)
        await first_started.wait()
        scheduler.schedule(message_root)
        release.set()
        await asyncio.wait_for(scheduler._queue.join(), timeout=1)
        tasks.cancel_scope.cancel()

    assert calls == 2
    assert scheduler.snapshot().scheduled == 2
    assert scheduler.snapshot().coalesced == 1
    assert scheduler.snapshot().delivered == 2


async def test_follow_coalesces_topics_and_unsubscribes_on_finish() -> None:
    bus = LocalTopicBus()
    scheduler = MessageRootScheduler(bus)
    message_root = MessageRoot(Empty(), access=Everyone(), scheduler=scheduler)
    message_root.refresh = AsyncCallRecorder()  # pyrefly: ignore
    scheduler.follow(message_root, bus.topic("build", "42"), bus.topic("group", "7"), bus.topic("index", "recent"))

    bus.publish(TopicName("build", "42"), TopicName("group", "7"), TopicName("index", "recent"))

    assert scheduler._queue.qsize() == 1

    await message_root.finish(disable=False)
    assert bus.snapshot().topics == ()


async def test_expiry_sweep_flushes_pause_chrome_once_and_renewal_rearms_it() -> None:
    now = datetime.now(UTC)
    interaction = interaction_harness()
    interaction.expires_at = now + timedelta(seconds=30)
    bus = LocalTopicBus()
    scheduler = MessageRootScheduler(bus, clock=lambda: now)
    message_root = MessageRoot(Empty(), access=Everyone(), scheduler=scheduler, expiry=PauseUpdates(warning=60))
    await message_root.send(delivered_to(message_harness(ephemeral=True), handle=delivery.handle_from(interaction)))

    assert message_root in scheduler._watched

    scheduler._sweep_once()
    await sd.drain(scheduler)

    written = interaction.response.edit_message.await_args.kwargs["view"]
    assert "Live updates paused" in str(written.to_components())
    assert scheduler._queue.empty()

    now += timedelta(seconds=1)
    scheduler._sweep_once()
    assert scheduler._queue.empty()

    assert message_root.handle is not None
    message_root.handle.expires_at = now + timedelta(minutes=10)  # pyrefly: ignore[bad-assignment]
    message_root.status = None
    now += timedelta(seconds=1)
    scheduler._sweep_once()
    assert scheduler._queue.empty()

    message_root.handle.expires_at = now + timedelta(seconds=20)  # pyrefly: ignore[bad-assignment]
    now += timedelta(seconds=1)
    scheduler._sweep_once()
    assert scheduler._queue.qsize() == 1


async def test_follow_cell_refreshes_on_commit_without_a_bus() -> None:
    class Selection(Reactive):
        selected: int = state(0)

    selection = Selection()
    scheduler = MessageRootScheduler()
    message_root = MessageRoot(Empty(), access=Everyone(), scheduler=scheduler)
    refresh = AsyncCallRecorder()
    message_root.refresh = refresh  # pyrefly: ignore
    scheduler.follow(message_root, CellAddress(selection, "selected"))

    with transaction():
        selection.selected = 1

    await sd.drain(scheduler)
    assert refresh.await_count == 1
