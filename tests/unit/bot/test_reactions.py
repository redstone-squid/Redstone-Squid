"""Dispatch guarantees of the shared raw-reaction router."""

import asyncio
import logging
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import asynccontextmanager
from types import SimpleNamespace
from typing import cast, override

import anyio
import discord
import pytest

from squid.bot.reactions import (
    ReactionClearEvent,
    ReactionEvent,
    ReactionFilter,
    ReactionResolver,
    ReactionRouter,
    reaction_handler,
)
from squid.runtime import BackgroundTaskSupervisor
from tests.support.discord import make_reaction_bot, make_reaction_payload


class RecordingSubscriber:
    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.events: list[ReactionEvent] = []

    async def on_reaction_add(self, event: ReactionEvent) -> None:
        if self.fail:
            msg = "subscriber failed"
            raise RuntimeError(msg)
        self.events.append(event)

    async def on_reaction_remove(self, event: ReactionEvent) -> None:
        self.events.append(event)


def callback_subscriber(
    consumer: str,
    *,
    reaction_filter: ReactionFilter | None = None,
    add: Callable[[ReactionEvent], Awaitable[None]] | None = None,
    remove: Callable[[ReactionEvent], Awaitable[None]] | None = None,
    clear: Callable[[ReactionClearEvent], Awaitable[None]] | None = None,
    clear_emoji: Callable[[ReactionClearEvent], Awaitable[None]] | None = None,
    recover_add: Callable[[ReactionEvent], Awaitable[None]] | None = None,
) -> object:
    """Build a subscriber, logged as `consumer`, whose @reaction_handler methods forward to plain callbacks.

    Passing recover_add declares the add handler with recover=True and sends
    recovery calls there instead of to add.
    """
    namespace: dict[str, object] = {"reaction_filter": reaction_filter or ReactionFilter()}
    if add is not None or recover_add is not None:

        async def handle_add(_self: object, event: ReactionEvent) -> None:
            callback = recover_add if event.recovering else add
            assert callback is not None
            await callback(event)

        namespace["handle_add"] = reaction_handler("add", recover=recover_add is not None)(handle_add)
    if remove is not None:

        async def handle_remove(_self: object, event: ReactionEvent) -> None:
            await remove(event)

        namespace["handle_remove"] = reaction_handler("remove")(handle_remove)
    if clear is not None:

        async def handle_clear(_self: object, event: ReactionClearEvent) -> None:
            await clear(event)

        namespace["handle_clear"] = reaction_handler("clear")(handle_clear)
    if clear_emoji is not None:

        async def handle_clear_emoji(_self: object, event: ReactionClearEvent) -> None:
            await clear_emoji(event)

        namespace["handle_clear_emoji"] = reaction_handler("clear_emoji")(handle_clear_emoji)
    cls = type(consumer, (), namespace)
    cls.__qualname__ = consumer
    return cls()


@asynccontextmanager
async def running_router(
    *, concurrency: int = 16, max_pending: int = 1024, shutdown_timeout: float = 10
) -> AsyncGenerator[ReactionRouter]:
    """Close the router before ending its supervisor, including when an assertion fails."""
    async with BackgroundTaskSupervisor().running() as supervisor:
        router = ReactionRouter(
            make_reaction_bot().bot,
            supervisor,
            concurrency=concurrency,
            max_pending=max_pending,
            shutdown_timeout=shutdown_timeout,
        )
        try:
            yield router
        finally:
            await router.close()


async def test_router_isolates_subscribers_and_unregisters() -> None:
    async with running_router() as router:
        working = RecordingSubscriber()
        failing = RecordingSubscriber(fail=True)
        working_subscription = router.subscribe(callback_subscriber("working", add=working.on_reaction_add))
        router.subscribe(callback_subscriber("failing", add=failing.on_reaction_add))

        await router.dispatch_add(make_reaction_payload())
        working_subscription.detach()
        await router.dispatch_add(make_reaction_payload())
        await router.close()

    assert len(working.events) == 1


async def test_router_shares_one_event_between_concurrent_subscribers() -> None:
    async with running_router() as router:
        first = RecordingSubscriber()
        second = RecordingSubscriber()
        router.subscribe(callback_subscriber("first", add=first.on_reaction_add))
        router.subscribe(callback_subscriber("second", add=second.on_reaction_add))

        await router.dispatch_add(make_reaction_payload())
        await router.close()

    assert first.events[0] is second.events[0]


async def test_add_then_remove_for_one_message_are_processed_in_order() -> None:
    async with running_router(concurrency=2, max_pending=2) as router:
        entered = asyncio.Event()
        release = asyncio.Event()
        calls: list[str] = []

        class OrderedSubscriber(RecordingSubscriber):
            @override
            async def on_reaction_add(self, event: ReactionEvent) -> None:
                calls.append("add-start")
                entered.set()
                await release.wait()
                calls.append("add-end")

            @override
            async def on_reaction_remove(self, event: ReactionEvent) -> None:
                calls.append("remove")

        subscriber = OrderedSubscriber()
        router.subscribe(
            callback_subscriber("ordered", add=subscriber.on_reaction_add, remove=subscriber.on_reaction_remove)
        )
        await router.dispatch_add(make_reaction_payload(message_id=10))
        await entered.wait()
        await router.dispatch_remove(make_reaction_payload(message_id=10, event_type="REACTION_REMOVE"))
        await asyncio.sleep(0)

        assert calls == ["add-start"]
        release.set()
        await router.close()
    assert calls == ["add-start", "add-end", "remove"]


async def test_bounded_queue_applies_backpressure_without_losing_order() -> None:
    async with running_router(concurrency=1, max_pending=1) as router:
        entered = asyncio.Event()
        release = asyncio.Event()
        third_finished = anyio.Event()
        calls: list[int] = []

        class SlowSubscriber(RecordingSubscriber):
            @override
            async def on_reaction_add(self, event: ReactionEvent) -> None:
                calls.append(event.payload.user_id)
                if event.payload.user_id == 1:
                    entered.set()
                    await release.wait()

        async def dispatch_third() -> None:
            await router.dispatch_add(make_reaction_payload(user_id=3))
            third_finished.set()

        subscriber = SlowSubscriber()
        router.subscribe(callback_subscriber("slow", add=subscriber.on_reaction_add))
        await router.dispatch_add(make_reaction_payload(user_id=1))
        await entered.wait()
        await router.dispatch_add(make_reaction_payload(user_id=2))
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(dispatch_third)
            await anyio.sleep(0)
            assert not third_finished.is_set()
            release.set()
            await third_finished.wait()
        await router.close()
    assert calls == [1, 2, 3]


async def test_shutdown_aborts_blocked_intake_and_reports_accepted_work(
    caplog: pytest.LogCaptureFixture,
) -> None:
    entered = anyio.Event()
    third_finished = anyio.Event()

    async def hang(_event: ReactionEvent) -> None:
        entered.set()
        await anyio.sleep_forever()

    async with BackgroundTaskSupervisor().running() as supervisor:
        router = ReactionRouter(
            make_reaction_bot().bot,
            supervisor,
            concurrency=1,
            max_pending=1,
            shutdown_timeout=0.01,
        )
        router.subscribe(callback_subscriber("hung", add=hang))
        await router.dispatch_add(make_reaction_payload(user_id=1))
        await entered.wait()
        await router.dispatch_add(make_reaction_payload(user_id=2))

        async def dispatch_third() -> None:
            await router.dispatch_add(make_reaction_payload(user_id=3))
            third_finished.set()

        async with anyio.create_task_group() as tasks:
            tasks.start_soon(dispatch_third)
            await anyio.sleep(0)
            with caplog.at_level(logging.ERROR, logger="squid.bot.reactions"):
                await router.close()
            await third_finished.wait()

    timeout = next(record for record in caplog.records if "did not drain" in record.getMessage())
    assert timeout.__dict__["squid.reaction.active_enqueues"] == 1
    assert timeout.__dict__["squid.reaction.accepted_pending"] == 2


@pytest.mark.parametrize(("reactor_id", "expected"), [(99, True), (40, False)])
async def test_event_recognizes_own_reaction(reactor_id: int, expected: bool) -> None:
    harness = make_reaction_bot(user_id=99)
    event = ReactionEvent(make_reaction_payload(user_id=reactor_id), "⭐", ReactionResolver(harness.bot, None))

    assert event.is_own_reaction is expected


@pytest.mark.parametrize("is_bot", [True, False, None])
async def test_humans_only_filter_does_not_change_shared_lookup(is_bot: bool | None) -> None:
    member = None if is_bot is None else cast(discord.Member, SimpleNamespace(bot=is_bot))
    harness = make_reaction_bot()
    event = ReactionEvent(make_reaction_payload(), "⭐", ReactionResolver(harness.bot, member))

    assert await event.member(humans_only=True) is (None if is_bot else member)
    assert await event.member() is member
