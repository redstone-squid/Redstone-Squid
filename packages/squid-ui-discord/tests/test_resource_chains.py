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
from squid_reactivity.topics import LocalTopicBus, Topic, TopicName
from squid_ui.ext.discord import Everyone, MessageRoot
from squid_ui.ext.discord import testing as sd
from squid_ui.ext.discord.messages.scheduler import MessageRootScheduler
from squid_ui.ext.discord.target_types import ComponentsV2Target
from squid_ui.ext.discord.testing import delivered_to, message_harness

TOPIC = TopicName("build", "1")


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


async def test_awaiting_a_resource_inside_a_loader_tracks_it() -> None:
    panel = Chain()
    await panel.node.reload()

    assert panel.build in panel.node.dependencies()
    assert panel.build_loads == 1, "awaiting a pending dependency settles it"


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


async def test_a_computed_reading_a_resource_rederives_when_it_reloads() -> None:
    class Derived(sl.Component[ComponentsV2Target]):
        def __init__(self) -> None:
            self.source = "v1"

        @sl.resource
        async def loaded(self) -> str:
            return self.source

        @sl.computed
        def shouted(self) -> str:
            return self.loaded.value.upper()

        @override
        def render(self):
            return sl.paragraph("x")

    panel = Derived()
    await panel.loaded.reload()
    assert panel.shouted == "V1"

    panel.source = "v2"
    await panel.loaded.reload()

    assert panel.shouted == "V2"


# --- The version ----------------------------------------------------------------------


async def test_every_transition_moves_the_version() -> None:
    """Dependents compare versions, so invalidation must advance the version before reloading."""
    panel = Chain()
    await panel.build.reload()
    versions = [panel.build.version]

    panel.build.invalidate()
    versions.append(panel.build.version)

    await panel.build.resolve()
    versions.append(panel.build.version)

    panel.build.replace("edited")
    versions.append(panel.build.version)

    assert versions == sorted(set(versions)), "re-pend, load and replace each move it"


async def test_a_failed_load_moves_the_version_too() -> None:
    class Breaks(sl.Component[ComponentsV2Target]):
        def __init__(self) -> None:
            self.fail = False

        @sl.resource
        async def value(self) -> str:
            if self.fail:
                message = "offline"
                raise RuntimeError(message)
            return "ok"

        @override
        def render(self):
            return sl.paragraph("x")

    panel = Breaks()
    await panel.value.reload()
    settled = panel.value.version

    panel.fail = True
    await panel.value.reload()

    assert isinstance(panel.value.status, sl.resources.Failed)
    assert panel.value.version > settled, "a dependent must re-derive against the failure"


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


async def test_a_publish_redraws_the_whole_chain_without_a_torn_paint() -> None:
    bus = LocalTopicBus()
    scheduler = MessageRootScheduler(bus)
    panel = Chain(changes=bus.topic("build", "1"))
    message: Any = message_harness()
    message_root = MessageRoot(panel, access=Everyone(), scheduler=scheduler, timeout=None)
    await message_root.send(delivered_to(message))

    assert panel.changes in message_root.followed, "a render reading only `node` still follows what `build` watched"

    panel.source = "v2"
    bus.publish(TOPIC)
    await message_root.refresh()

    drawn = [texts(call.kwargs["view"]) for call in message.edit.await_args_list]
    assert drawn[-1] == "card(v2)"
    assert "card(v1)" not in drawn[1:], "no paint pairs the new input with the old derivation"


async def test_two_independent_resources_still_settle_together() -> None:
    """Both resources settle before one complete atomic presentation is delivered."""
    loads = {"left": 0, "right": 0}

    class Pair(sl.Component[ComponentsV2Target]):
        @sl.resource(pending=sl.resources.PendingMode.ATOMIC)
        async def left(self) -> str:
            loads["left"] += 1
            return "L"

        @sl.resource(pending=sl.resources.PendingMode.ATOMIC)
        async def right(self) -> str:
            loads["right"] += 1
            return "R"

        @override
        def render(self):
            left = self.left.status
            right = self.right.status
            if isinstance(left, sl.resources.Ready) and isinstance(right, sl.resources.Ready):
                return sl.paragraph(f"{left.value}{right.value}")
            return sl.paragraph("loading")

    message_root = MessageRoot(Pair(), access=Everyone(), timeout=None)
    message: Any = message_harness()
    sent: list[str] = []

    async def destination(presentation) -> Any:
        sent.append(texts(presentation.layout))
        return await delivered_to(message)(presentation)

    await message_root.send(destination)

    assert sent == ["LR"]
    assert loads == {"left": 1, "right": 1}
    message.edit.assert_not_awaited()


# --- Cycles ---------------------------------------------------------------------------


async def test_a_resource_that_awaits_itself_names_itself() -> None:
    class Ouroboros(sl.Component[ComponentsV2Target]):
        @sl.resource
        async def value(self) -> int:
            return await self.value + 1

        @override
        def render(self):
            return sl.paragraph("x")

    panel = Ouroboros()
    await panel.value.reload()

    state = panel.value.status
    assert isinstance(state, sl.resources.Failed)
    assert isinstance(state.error, ReactiveCycleError)
    assert state.error.path == ("Ouroboros.value", "Ouroboros.value")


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


async def test_a_cycle_reports_the_ring_without_the_run_up_to_it() -> None:
    """`entry` is not part of the cycle, so naming it would send the reader to the wrong line."""

    class Three(sl.Component[ComponentsV2Target]):
        @sl.resource
        async def entry(self) -> int:
            return await self.a

        @sl.resource
        async def a(self) -> int:
            return await self.b

        @sl.resource
        async def b(self) -> int:
            return await self.a

        @override
        def render(self):
            return sl.paragraph("x")

    panel = Three()
    await panel.entry.reload()

    state = panel.entry.status
    assert isinstance(state, sl.resources.Failed)
    assert isinstance(state.error, ReactiveCycleError)
    assert state.error.path == ("Three.a", "Three.b", "Three.a")
    assert "cycle: Three.a -> Three.b -> Three.a" in str(state.error)


async def test_two_resources_awaiting_one_shared_input_is_not_a_cycle() -> None:
    """A diamond is not a ring: the guard must be a path check, not a visited set."""

    class Diamond(sl.Component[ComponentsV2Target]):
        def __init__(self) -> None:
            self.base_loads = 0

        @sl.resource
        async def base(self) -> int:
            self.base_loads += 1
            return 1

        @sl.resource
        async def left(self) -> int:
            return await self.base + 1

        @sl.resource
        async def right(self) -> int:
            return await self.base + 2

        @sl.resource
        async def total(self) -> int:
            return await self.left + await self.right

        @override
        def render(self):
            return sl.paragraph("x")

    panel = Diamond()
    await panel.total.reload()

    assert panel.total.value == 5
    assert panel.base_loads == 1, "the shared input settled once and was reused"


async def test_a_cycle_through_a_computed_is_named_across_both_kinds() -> None:
    """The stack is shared for this: neither guard alone could see the whole ring."""

    class Mixed(sl.Component[ComponentsV2Target]):
        @sl.resource
        async def loaded(self) -> int:
            return self.doubled + 1

        @sl.computed
        def doubled(self) -> int:
            return self.loaded.value * 2

        @override
        def render(self):
            return sl.paragraph("x")

    panel = Mixed()
    await panel.loaded.reload()

    state = panel.loaded.status
    assert isinstance(state, sl.resources.Failed)
    assert isinstance(state.error, ReactiveCycleError)
    assert state.error.path == ("Mixed.loaded", "Mixed.doubled", "Mixed.loaded")


async def test_async_computed_delivers_matching_heading_and_card() -> None:
    class BuildCard(sl.Component[ComponentsV2Target]):
        selected: str = sl.state("A")

        @sl.computed
        async def build(self) -> str:
            return self.selected

        @sl.computed
        async def card(self) -> str:
            return f"card({self.build})"

        @sl.computed
        def title(self) -> str:
            return f"{self.selected}: {self.card}"

        @override
        def render(self):
            return sl.paragraph(self.title)

    panel = BuildCard()
    message: Any = message_harness()
    sent: list[str] = []

    async def destination(presentation) -> Any:
        sent.append(texts(presentation.layout))
        return await delivered_to(message)(presentation)

    root = MessageRoot(panel, access=Everyone(), timeout=None)
    await root.send(destination)
    assert sent == ["A: card(A)"]
    message.edit.assert_not_awaited()

    panel.selected = "B"
    await root.refresh()
    assert [texts(call.kwargs["view"]) for call in message.edit.await_args_list] == ["B: card(B)"]
