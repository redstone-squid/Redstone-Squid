"""Async resources can depend on other async resources.

In the main example, `node` awaits `build`, which watches a topic. Publishing that topic
must invalidate both resources, and delivery must wait for both new values. The cycle
tests distinguish a dependency loop from several resources sharing one input.
"""

from typing import Any, override

import discord

import squid_ui as sl
import squid_ui.ext.discord
from squid_reactivity import ReactiveCycleError
from squid_reactivity.topics import LocalTopicBus, Topic
from squid_ui.ext.discord import Everyone, MessageRoot
from squid_ui.ext.discord import testing as sd
from squid_ui.ext.discord.target_types import ComponentsV2Target
from squid_ui.ext.discord.testing import message_harness


class Chain(sl.Component[ComponentsV2Target]):
    """`node` derives from `build`, which watches a topic."""

    def __init__(self, source: str = "v1", *, changes: Topic | None = None) -> None:
        self.changes = changes if changes is not None else LocalTopicBus().topic("build", "1")
        self.source = source
        self.build_loads = 0
        self.node_loads = 0
        self.seen: list[str] = []

    @sl.resource(pending=sl.resources.PendingMode.ATOMIC)
    async def build(self) -> str:
        self.build_loads += 1
        self.changes.watch()
        return self.source

    @sl.resource(pending=sl.resources.PendingMode.ATOMIC)
    async def node(self) -> str:
        self.node_loads += 1
        value = await self.build
        self.seen.append(value)
        return f"card({value})"

    @override
    def render(self):
        match self.node.status:
            case sl.resources.Ready(value=value):
                return sl.paragraph(value)
            case _:
                return sl.paragraph("loading")


def texts(view: discord.ui.LayoutView) -> str:
    """Join serialized display texts for whole-render assertions."""
    return "\n".join(sd.payload_texts(view))


# --- Tracking -------------------------------------------------------------------------


async def test_a_publish_two_links_up_repends_the_dependent() -> None:
    panel = Chain()
    await panel.node.reload()
    assert panel.node.value == "card(v1)"

    panel.source = "v2"
    panel.changes.publish()

    # `node` never read the topic; it read `build`, which did. Asking `node` whether it moved
    # re-checks `build`, which re-checks the topic.
    assert panel.node.pending

    await panel.node.reload()
    assert panel.node.value == "card(v2)"
    assert panel.seen == ["v1", "v2"], "the second load saw the new value, never the old one"


# --- The version ----------------------------------------------------------------------


# --- Through a message root -----------------------------------------------------------


async def test_a_chain_settles_in_one_send_and_draws_once() -> None:
    panel = Chain()
    message: Any = message_harness()
    sent: list[discord.ui.LayoutView] = []

    async def destination(presentation) -> Any:
        sent.append(presentation.layout)
        from squid_ui.ext.discord.delivery import DeliveryResult, handle_for

        return DeliveryResult(message, handle_for(message))

    message_root = MessageRoot(panel, access=Everyone(), timeout=None)
    await message_root.send(destination)

    assert texts(sent[-1]) == "card(v1)"
    assert len(sent) == 1
    message.edit.assert_not_awaited()
    assert panel.build_loads == 1
    assert panel.node_loads == 1, "the chain settled itself inside one loader"


# --- Cycles ---------------------------------------------------------------------------


async def test_a_mutual_cycle_names_the_whole_path_not_the_link_that_closed_it() -> None:
    """`left` awaiting `right` is fine and `right` awaiting `left` is fine; the pair is not."""

    class Pair(sl.Component[ComponentsV2Target]):
        @sl.resource
        async def left(self) -> int:
            return await self.right + 1

        @sl.resource
        async def right(self) -> int:
            return await self.left + 1

        @override
        def render(self):
            return sl.paragraph("x")

    panel = Pair()
    await panel.left.reload()

    state = panel.left.status
    assert isinstance(state, sl.resources.Failed)
    assert isinstance(state.error, ReactiveCycleError)
    assert state.error.path == ("Pair.left", "Pair.right", "Pair.left")
