"""Message roots refresh when a topic used by their content changes.

A resource loader declares its dependency with `sl.runtime.watch(topic)`. When a component
renders that resource, the message root must also follow the topic so a publication can
reload the value and refresh the message. These tests cover that indirect dependency as
well as topics watched directly during render. `test_shared_follow.py` covers the same
subscription updates for `sl.Reactive` cells.
"""

from typing import Any, override

import discord

import squid_ui as sl
from squid_reactivity.resources import PendingMode
from squid_reactivity.topics import LocalTopicBus, Topic, TopicName
from squid_ui import Component, resource, state
from squid_ui.ext.discord import Everyone, MessageRoot
from squid_ui.ext.discord import testing as sd
from squid_ui.ext.discord.messages.scheduler import MessageRootScheduler
from squid_ui.ext.discord.primitives import Text
from squid_ui.ext.discord.target_types import ComponentsV2Target
from squid_ui.ext.discord.testing import delivered_to, message_harness

BUILD = TopicName("build", "1")
OTHER = TopicName("build", "2")


class Watcher(Component[ComponentsV2Target]):
    """One resource, one watched topic, chosen by state so a branch can drop it."""

    topic: TopicName = state(default=BUILD)

    def __init__(self, bus: LocalTopicBus, load, *, topics: tuple[TopicName, ...] | None = None) -> None:
        self._bus = bus
        self._load = load
        self._topics = topics

    @resource(pending=PendingMode.ATOMIC)
    async def value(self) -> str:
        for name in self._topics if self._topics is not None else (self.topic,):
            self._bus.topic(name.kind, name.key).watch()
        return await self._load()

    @override
    def render(self):
        match self.value.status:
            case sl.resources.Ready(value=value):
                return Text(f"ready:{value}")
            case _:
                return Text("pending")


def counting_loader(values: list[str]):
    loads = 0

    async def load() -> str:
        nonlocal loads
        loads += 1
        return values[min(loads - 1, len(values) - 1)]

    return load, lambda: loads


def texts(view: discord.ui.LayoutView) -> str:
    """Join the rendered text fragments for whole-message assertions."""
    return "\n".join(sd.payload_texts(view))


async def mounted(
    panel: Component[Any, Any], bus: LocalTopicBus, scheduler: MessageRootScheduler
) -> tuple[MessageRoot, Any]:
    message: Any = message_harness()
    message_root = MessageRoot(panel, access=Everyone(), scheduler=scheduler, timeout=None)
    await message_root.send(delivered_to(message))
    return message_root, message


# --- The bridge -----------------------------------------------------------------------


# --- Refreshing -----------------------------------------------------------------------


async def test_one_publish_refreshes_a_watching_message_root_exactly_once() -> None:
    bus = LocalTopicBus()
    scheduler = MessageRootScheduler(bus)
    load, _ = counting_loader(["first"])
    message_root, message = await mounted(Watcher(bus, load), bus, scheduler)
    refreshes = 0

    async def refresh(*, links=(), reuse_committed=False) -> None:
        nonlocal refreshes
        refreshes += 1

    message_root.refresh = refresh  # pyright: ignore[reportAttributeAccessIssue]  # a stub for the one `refresh(links=...)` call the scheduler makes  # pyrefly: ignore

    bus.publish(BUILD)
    await sd.drain(scheduler)

    assert refreshes == 1


async def test_a_publish_reloads_the_resource_and_redraws_the_new_value() -> None:
    bus = LocalTopicBus()
    scheduler = MessageRootScheduler(bus)
    load, loads = counting_loader(["first", "second"])
    message_root, message = await mounted(Watcher(bus, load), bus, scheduler)
    assert loads() == 1

    bus.publish(BUILD)
    await sd.drain(scheduler)

    assert loads() == 2
    assert "ready:second" in texts(message.edit.await_args.kwargs["view"])


async def test_an_unrelated_publish_does_not_reload() -> None:
    bus = LocalTopicBus()
    scheduler = MessageRootScheduler(bus)
    load, loads = counting_loader(["first", "second"])
    await mounted(Watcher(bus, load), bus, scheduler)

    bus.publish(OTHER)
    await sd.drain(scheduler)

    assert loads() == 1


# --- Publication before the first subscription -----------------------------------------


# --- Reconciliation, mirroring the shared-cell cases ----------------------------------


async def test_a_dropped_conditional_watch_stops_refreshing_once_delivered() -> None:
    bus = LocalTopicBus()
    scheduler = MessageRootScheduler(bus)
    load, _ = counting_loader(["first", "second"])
    panel = Watcher(bus, load)
    message_root, message = await mounted(panel, bus, scheduler)
    assert tuple(address for address in message_root.followed if isinstance(address, Topic)) == (
        bus.topic(BUILD.kind, BUILD.key),
    )

    panel.topic = OTHER
    await message_root.refresh()

    assert tuple(address for address in message_root.followed if isinstance(address, Topic)) == (
        bus.topic(OTHER.kind, OTHER.key),
    )
    assert {snapshot.topic for snapshot in bus.snapshot().topics} == {OTHER}


# --- The cell itself ------------------------------------------------------------------


# --- Against the resource's own machinery ---------------------------------------------
