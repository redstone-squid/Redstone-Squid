"""Message roots subscribe to changes in the shared cells their renders read.

A staged render may need different cells from the message still on screen. These tests check
that both sets remain observed during delivery and that successful delivery retires old reads.
"""

import asyncio
import gc
import weakref
from dataclasses import KW_ONLY, dataclass
from typing import Any, override

import anyio
import discord
import pytest

import squid_ui as ui
from squid_reactivity import transaction
from squid_reactivity.topics import CellAddress, LocalTopicBus
from squid_ui import Component, PressEvent, Reactive, state
from squid_ui.ext.discord import Everyone, MessageRoot, testing
from squid_ui.ext.discord.messages.scheduler import MessageRootScheduler
from squid_ui.ext.discord.primitives import Button, Row, Text
from squid_ui.ext.discord.target_types import ComponentsV2Target
from squid_ui.ext.discord.testing import delivered_to, interaction_harness, message_harness, press_label
from squid_ui.profiling import PresentationStatus


@dataclass(frozen=True, slots=True)
class Member:
    user_id: int


class Workspace(Reactive):
    selected: int | None = state(None)
    detail: str = state("")


class Panel(Component[ComponentsV2Target]):
    workspace: Workspace
    show_detail: bool = state(False)

    @override
    def render(self):
        text = (
            f"{self.workspace.selected} {self.workspace.detail}" if self.show_detail else str(self.workspace.selected)
        )
        return [Text(text), Row((Button(label="pick", on_click=self.pick, key="pick"),))]

    async def pick(self, event: PressEvent) -> None:
        self.workspace.selected = 7


class Writer(Component[ComponentsV2Target]):
    """Write a rendered shared cell so tests can check repainting within the same interaction."""

    workspace: Workspace
    _: KW_ONLY
    busy: ui.interactions.BusySpec | None = None
    run: Any = None

    @override
    def render(self):
        return [
            Text(str(self.workspace.selected)),
            Row(
                (
                    Button(label="pick", on_click=self.pick, key="pick", busy=self.busy),
                    Button(label="aside", on_click=self.aside, key="aside"),
                    Button(label="boom", on_click=self.boom, key="boom"),
                )
            ),
        ]

    async def pick(self, event: PressEvent) -> None:
        if self.run is not None:
            await self.run()
        self.workspace.selected = 7

    async def aside(self, event: PressEvent) -> None:
        self.workspace.detail = "unrendered"

    async def boom(self, event: PressEvent) -> None:
        self.workspace.selected = 7
        message = "handler failed"
        raise RuntimeError(message)


class Swapper(Component[ComponentsV2Target]):
    """Read either selected or detail, so a staged render can replace its dependency entirely.

    Panel only adds or removes the detail read while always keeping selected. This fixture checks
    that the old read remains observed until the replacement has reached Discord.
    """

    workspace: Workspace

    other: bool = state(False)

    @override
    def render(self):
        text = self.workspace.detail if self.other else str(self.workspace.selected)
        return [
            Text(text),
            Row(
                (
                    Button(label="pick", on_click=self.pick, key="pick"),
                    Button(label="detail", on_click=self.write_detail, key="detail"),
                )
            ),
        ]

    async def pick(self, event: PressEvent) -> None:
        self.workspace.selected = 7

    async def write_detail(self, event: PressEvent) -> None:
        self.workspace.detail = "new detail"


def _texts(view: discord.ui.LayoutView) -> str:
    """Join the rendered text fragments for whole-message assertions."""
    return "\n".join(testing.payload_texts(view))


def address(workspace: Workspace, name: str) -> CellAddress:
    return CellAddress(workspace, name)


@pytest.mark.parametrize("bus", [None, LocalTopicBus()])
async def test_two_mounts_react_once_each_to_one_commit(bus: LocalTopicBus | None) -> None:
    scheduler = MessageRootScheduler(bus)
    workspace = Workspace()
    message_roots = [MessageRoot(Panel(workspace), access=Everyone(), scheduler=scheduler) for _ in range(2)]
    refreshes: dict[str, int] = {}
    for message_root in message_roots:
        await message_root.send(delivered_to(message_harness()))
        assert address(workspace, "selected") in message_root.followed

        def counted(message_root: MessageRoot = message_root):
            async def refresh(*, links=(), reuse_committed=False) -> None:
                refreshes[message_root.id] = refreshes.get(message_root.id, 0) + 1

            return refresh

        message_root.refresh = counted()  # pyright: ignore[reportAttributeAccessIssue]  # a stub for the one `refresh(links=...)` call the scheduler makes  # pyrefly: ignore

    with transaction():
        workspace.selected = 3
        workspace.selected = 4
    await testing.drain(scheduler)

    assert refreshes == {message_roots[0].id: 1, message_roots[1].id: 1}


async def test_backdated_scheduled_refresh_skips_render_planning_and_drawing(monkeypatch) -> None:
    bus = LocalTopicBus()
    scheduler = MessageRootScheduler(bus)
    workspace = Workspace()

    class Parity(Component[ComponentsV2Target]):
        @override
        def setup(self) -> None:
            self.renders = 0

        @ui.computed
        def even(self) -> bool:
            return (workspace.selected or 0) % 2 == 0

        @override
        def render(self) -> Text:
            self.renders += 1
            return Text(str(self.even))

    component = Parity()
    message_root = MessageRoot(component, access=Everyone(), scheduler=scheduler, timeout=None)
    message: Any = message_harness()
    await message_root.send(delivered_to(message))
    issued = message_root._presenter.publication.issued

    def unexpected(*_args, **_kwargs):
        message = "a backdated scheduled refresh must reuse the committed owner plan"
        raise AssertionError(message)

    monkeypatch.setattr(message_root._presenter, "plan_tree", unexpected)
    monkeypatch.setattr(message_root._presenter, "_renderer", unexpected)

    with transaction():
        workspace.selected = 2
    await testing.drain(scheduler)

    assert component.renders == 1
    assert message_root._presenter.publication.issued == issued
    assert message.edit.await_count == 0
    assert scheduler.snapshot().unchanged == 1


async def test_equal_computed_value_switches_the_mounts_followed_branch() -> None:
    class Values(Reactive):
        use_b: bool = state(False)
        a: int = state(1)
        b: int = state(1)

    bus = LocalTopicBus()
    scheduler = MessageRootScheduler(bus)
    values = Values()

    class Panel(Component[ComponentsV2Target]):
        @override
        def setup(self) -> None:
            self.renders = 0

        @ui.computed
        def value(self) -> int:
            return values.b if values.use_b else values.a

        @override
        def render(self) -> Text:
            self.renders += 1
            return Text(str(self.value))

    component = Panel()
    message_root = MessageRoot(component, access=Everyone(), scheduler=scheduler, timeout=None)
    message: Any = message_harness()
    await message_root.send(delivered_to(message))
    use_b = CellAddress(values, "use_b")
    a = CellAddress(values, "a")
    b = CellAddress(values, "b")
    assert message_root.followed == (use_b, a)

    with transaction():
        values.use_b = True
    await testing.drain(scheduler)

    assert component.renders == 1
    assert message.edit.await_count == 0
    assert message_root.followed == (use_b, b)
    assert scheduler.snapshot().unchanged == 1

    with transaction():
        values.b = 2
    await testing.drain(scheduler)

    assert component.renders == 2
    assert message.edit.await_count == 1
    assert _texts(message.edit.await_args.kwargs["view"]) == "2"


async def test_explicit_scheduler_request_resamples_opaque_component_inputs() -> None:
    bus = LocalTopicBus()
    scheduler = MessageRootScheduler(bus)

    class Opaque(Component[ComponentsV2Target]):
        @override
        def setup(self) -> None:
            self.value = "first"
            self.renders = 0

        @override
        def render(self) -> Text:
            self.renders += 1
            return Text(self.value)

    component = Opaque()
    message_root = MessageRoot(component, access=Everyone(), scheduler=scheduler, timeout=None)
    message: Any = message_harness()
    await message_root.send(delivered_to(message))
    component.value = "second"

    scheduler.schedule(message_root)
    await testing.drain(scheduler)

    assert component.renders == 2
    assert "second" in str(message.edit.await_args.kwargs["view"].to_components())


async def test_a_dropped_conditional_read_stops_refreshing() -> None:
    bus = LocalTopicBus()
    scheduler = MessageRootScheduler(bus)
    workspace = Workspace()
    panel = Panel(workspace)
    panel.show_detail = True
    message_root = MessageRoot(panel, access=Everyone(), scheduler=scheduler)
    await message_root.send(delivered_to(message_harness()))
    assert set(message_root.followed) == {
        CellAddress(panel, "show_detail"),
        CellAddress(panel, "workspace"),
        address(workspace, "selected"),
        address(workspace, "detail"),
    }

    panel.show_detail = False
    await message_root.refresh()
    assert address(workspace, "selected") in message_root.followed
    assert bus.snapshot().topics == ()


async def test_a_discarded_staged_render_leaves_no_permanent_follow() -> None:
    """Over-subscribe, never under-subscribe: a failed delivery's follow is dropped next render."""
    bus = LocalTopicBus()
    scheduler = MessageRootScheduler(bus)
    workspace = Workspace()
    panel = Panel(workspace)
    message_root = MessageRoot(panel, access=Everyone(), scheduler=scheduler)
    await message_root.send(delivered_to(message_harness()))

    panel.show_detail = True
    candidate = message_root._presenter.stage()
    assert set(message_root.followed) == {
        CellAddress(panel, "show_detail"),
        CellAddress(panel, "workspace"),
        address(workspace, "selected"),
        address(workspace, "detail"),
    }
    message_root._presenter.publication.discard(candidate)

    panel.show_detail = False
    await message_root.refresh()
    assert address(workspace, "selected") in message_root.followed


async def test_a_discarded_staged_render_keeps_the_visible_generations_follow() -> None:
    """The unsafe direction: a render that stopped reading a cell may not unfollow it early.

    The message still shows `selected`, so dropping that subscription while the candidate is
    only staged leaves the panel deaf to every later write -- the bus is not durable, so
    nothing replays it once a successful render subscribes again.
    """
    bus = LocalTopicBus()
    scheduler = MessageRootScheduler(bus)
    workspace = Workspace()
    panel = Swapper(workspace)
    message_root = MessageRoot(panel, access=Everyone(), scheduler=scheduler)
    await message_root.send(delivered_to(message_harness()))
    assert address(workspace, "selected") in message_root.followed

    panel.other = True
    candidate = message_root._presenter.stage()
    message_root._presenter.publication.discard(candidate)
    assert address(workspace, "selected") in message_root.followed

    refreshes = 0

    async def refresh(*, links=(), reuse_committed=False) -> None:
        nonlocal refreshes
        refreshes += 1

    message_root.refresh = refresh  # pyright: ignore[reportAttributeAccessIssue]  # a stub for the one `refresh(links=...)` call the scheduler makes  # pyrefly: ignore
    with transaction():
        workspace.selected = 3
    await testing.drain(scheduler)
    assert refreshes == 1


async def test_a_delivered_render_retires_what_the_old_one_needed() -> None:
    """Drop the old render's subscriptions once the replacement reaches Discord."""
    bus = LocalTopicBus()
    scheduler = MessageRootScheduler(bus)
    workspace = Workspace()
    panel = Swapper(workspace)
    message_root = MessageRoot(panel, access=Everyone(), scheduler=scheduler)
    await message_root.send(delivered_to(message_harness()))

    panel.other = True
    await message_root.refresh()
    assert message_root.followed == (
        CellAddress(panel, "other"),
        CellAddress(panel, "workspace"),
        address(workspace, "detail"),
    )
    assert bus.snapshot().topics == ()


async def test_no_follow_outlives_its_root() -> None:
    bus = LocalTopicBus()
    scheduler = MessageRootScheduler(bus)
    workspace = Workspace()
    message_root = MessageRoot(Panel(workspace), access=Everyone(), scheduler=scheduler)
    await message_root.send(delivered_to(message_harness()))
    assert message_root.followed

    await message_root.finish(disable=False)
    assert message_root.followed == ()
    assert bus.snapshot().topics == ()


async def test_a_namespace_dropped_by_its_last_message_root_is_collected() -> None:
    bus = LocalTopicBus()
    scheduler = MessageRootScheduler(bus)
    workspace = Workspace()
    gone = weakref.ref(workspace)
    message_root = MessageRoot(Panel(workspace), access=Everyone(), scheduler=scheduler)
    await message_root.send(delivered_to(message_harness()))
    await message_root.finish(disable=False)

    del workspace, message_root
    gc.collect()
    assert gone() is None


async def test_reactive_observation_needs_no_topic_bus(caplog: pytest.LogCaptureFixture) -> None:
    bus = LocalTopicBus()
    workspace = Workspace()
    message_root = MessageRoot(Panel(workspace), access=Everyone())
    with caplog.at_level("WARNING"):
        await message_root.send(delivered_to(message_harness()))
        await message_root.refresh()
    assert not any("scheduler has no topic bus" in record.message for record in caplog.records)
    assert address(workspace, "selected") in message_root.followed


class TestSelfWrites:
    """A mount that writes a cell it renders repaints in the click, not one edit later."""

    def panel(self, *, busy: ui.interactions.BusySpec | None = None, run=None) -> tuple[Workspace, Writer, MessageRoot]:
        bus = LocalTopicBus()
        workspace = Workspace()
        panel = Writer(workspace, busy=busy, run=run)
        return workspace, panel, MessageRoot(panel, access=Everyone(), timeout=None, pending_after=30)

    async def test_the_writing_message_root_repaints_in_its_own_interaction(self) -> None:
        workspace, _, message_root = self.panel()
        await message_root.send(delivered_to(message_harness()))
        interaction = interaction_harness()

        await press_label(message_root, "pick", interaction)

        assert workspace.selected == 7
        assert interaction.response.edit_message.await_count == 1, "the click edits, it does not defer"
        assert interaction.response.defer.await_count == 0
        assert "7" in _texts(interaction.response.edit_message.await_args.kwargs["view"])

    async def test_the_reactor_suppresses_the_self_published_render(self) -> None:
        bus = LocalTopicBus()
        scheduler = MessageRootScheduler(bus)
        workspace = Workspace()
        message_root = MessageRoot(Writer(workspace), access=Everyone(), scheduler=scheduler, timeout=None)
        message: Any = message_harness()
        await message_root.send(delivered_to(message))
        interaction = interaction_harness()

        await press_label(message_root, "pick", interaction)
        await testing.drain(scheduler)

        interaction.response.edit_message.assert_awaited_once()
        message.edit.assert_not_awaited()
        assert scheduler.snapshot().unchanged == 1
        assert message_root.snapshot().suppressed == 1

    async def test_a_suppressed_refresh_keeps_the_live_generation_dispatchable(self) -> None:
        workspace, _, message_root = self.panel()
        await message_root.send(delivered_to(message_harness()))
        generation = message_root.generation

        status = await message_root.refresh()
        interaction = interaction_harness()
        await press_label(message_root, "aside", interaction, generation=generation)

        assert status is PresentationStatus.UNCHANGED
        assert message_root.generation == generation
        assert workspace.detail == "unrendered"

    async def test_it_works_without_a_reactor_to_deliver_the_topic(self) -> None:
        """The observed set is what the render read; subscribing is a separate, optional thing."""
        _, _, message_root = self.panel()
        await message_root.send(delivered_to(message_harness()))
        assert message_root.followed == message_root.observed
        assert message_root.observed != ()

        interaction = interaction_harness()
        await press_label(message_root, "pick", interaction)
        assert interaction.response.edit_message.await_count == 1

    async def test_a_write_to_a_cell_it_does_not_render_changes_nothing(self) -> None:
        _, panel, message_root = self.panel()
        await message_root.send(delivered_to(message_harness()))
        interaction = interaction_harness()

        await press_label(message_root, "aside", interaction)

        assert interaction.response.edit_message.await_count == 0, "nothing it shows moved"
        assert interaction.response.defer.await_count == 1

    async def test_a_feedback_action_does_not_flash_the_stale_scene(self) -> None:
        """Completing a busy action must show its new state rather than restore the earlier scene."""
        release = asyncio.Event()
        workspace, _, message_root = self.panel(busy=ui.interactions.BusySpec(pending="Working…"), run=release.wait)
        message_root.pending_after = 0
        await message_root.send(delivered_to(message_harness()))
        interaction = interaction_harness()

        async def press() -> None:
            await press_label(message_root, "pick", interaction)

        async with anyio.create_task_group() as tasks:
            tasks.start_soon(press)
            while not interaction.response.edit_message.await_count:
                await asyncio.sleep(0)
            release.set()

        assert workspace.selected == 7
        final = interaction.followup.edit_message.await_args.kwargs["view"]
        assert "7" in _texts(final), "the last paint is the new scene, not the restored old one"

    async def test_a_rolled_back_action_leaves_the_message_root_clean(self) -> None:
        _, _, message_root = self.panel()
        await message_root.send(delivered_to(message_harness()))
        interaction = interaction_harness()

        await press_label(message_root, "boom", interaction)

        assert not message_root.pending, "the commit hook never ran, so nothing marked it dirty"

    async def test_a_write_racing_a_candidate_survives_its_commit(self) -> None:
        workspace, _, message_root = self.panel()
        message: Any = message_harness()
        await message_root.send(delivered_to(message))
        started = asyncio.Event()
        release = asyncio.Event()

        async def edit(*args: Any, **kwargs: Any) -> Any:
            started.set()
            await release.wait()
            return message

        message.edit = edit
        workspace.selected = 3
        interaction = interaction_harness()

        async def dispatch() -> None:
            await press_label(message_root, "pick", interaction)

        async with anyio.create_task_group() as tasks:
            tasks.start_soon(message_root.refresh)
            await started.wait()
            tasks.start_soon(dispatch)
            # pyright narrows `selected` to the 3 assigned above; the dispatch task is what writes 7.
            while workspace.selected != 7:  # pyright: ignore[reportUnnecessaryComparison]
                await asyncio.sleep(0)
            release.set()

        interaction.response.defer.assert_awaited_once()
        interaction.followup.edit_message.assert_awaited_once()
        assert "7" in _texts(interaction.followup.edit_message.await_args.kwargs["view"])
        assert not message_root.pending

    async def test_a_write_to_an_in_flight_candidates_new_read_keeps_it_dirty(self) -> None:
        bus = LocalTopicBus()
        workspace = Workspace()
        panel = Swapper(workspace)
        message_root = MessageRoot(panel, access=Everyone(), timeout=None, pending_after=30)
        message: Any = message_harness()
        await message_root.send(delivered_to(message))
        assert message_root.observed == (
            CellAddress(panel, "other"),
            CellAddress(panel, "workspace"),
            address(workspace, "selected"),
        )

        started = asyncio.Event()
        release = asyncio.Event()

        async def edit(*args: Any, **kwargs: Any) -> Any:
            started.set()
            await release.wait()
            return message

        message.edit = edit
        panel.other = True
        interaction = interaction_harness()

        async def dispatch() -> None:
            await press_label(message_root, "detail", interaction)

        async with anyio.create_task_group() as tasks:
            tasks.start_soon(message_root.refresh)
            await started.wait()
            assert address(workspace, "detail") in message_root.followed
            tasks.start_soon(dispatch)
            while workspace.detail != "new detail":
                await asyncio.sleep(0)
            release.set()

        interaction.response.defer.assert_awaited_once()
        interaction.followup.edit_message.assert_awaited_once()
        assert "new detail" in _texts(interaction.followup.edit_message.await_args.kwargs["view"])
        assert not message_root.pending
