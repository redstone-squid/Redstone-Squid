"""Screen flows commit results under fresh authority and own child shutdown."""

from typing import Any, override

import anyio
import pytest

import squid_ui as ui
import squid_ui.ext.discord as sd
from squid_ui.ext.discord import ActionEvent, Presented, PressEvent, Request, ResponseSpec, Screen, SessionSpec
from squid_ui.ext.discord.screen import Cancelled, Completed, ScreenCancelReason, ScreenResultEvent
from squid_ui.ext.discord.target_types import ComponentsV2Target
from squid_ui.ext.discord.testing import StagedUI


class Choice(Screen[str]):
    policy = ResponseSpec(session=SessionSpec("choice"))

    @override
    def setup(self) -> None:
        self.fail = False
        self.closed: list[Completed[str] | Cancelled] = []

    @override
    def render(self) -> ui.LayoutNode[ComponentsV2Target, Request]:
        return ui.actions(
            ui.action("Choose", self.choose, key="choose"),
            ui.action("Cancel", self.cancel_choice, key="cancel"),
            key="actions",
            overflow="menu",
        )

    async def choose(self, event: PressEvent) -> None:
        self.complete(event, "chosen")
        assert self.outcome is None
        if self.fail:
            raise ValueError("rollback choice")

    async def cancel_choice(self, event: PressEvent) -> None:
        self.cancel(event)

    @override
    async def on_close(self, outcome: Completed[str] | Cancelled) -> None:
        self.closed.append(outcome)


class Selection(ui.Reactive):
    value: str = ui.state("")


class Parent(Screen[str]):
    policy = ResponseSpec(session=SessionSpec("parent"))

    @override
    def setup(self) -> None:
        self.child = Choice()
        self.presentations: list[Presented[Screen[str]]] = []
        self.cancelled: list[Cancelled] = []
        self.fail_callback = False
        self.finish_in_callback = False
        self.fail_open = False
        self.install(Selection)

    @override
    def render(self) -> ui.LayoutNode[ComponentsV2Target, Request]:
        return ui.stack(
            ui.paragraph(ui.use(Selection).value or "Waiting"),
            ui.actions(ui.action("Open", self.open, key="open"), key="actions", overflow="menu"),
        )

    @property
    def presented(self) -> Presented[Screen[str]] | None:
        return self.presentations[-1] if self.presentations else None

    async def open(self, event: PressEvent) -> None:
        result = await self.open_child(event, self.child, on_result=self.accept, on_cancel=self.cancelled_child)
        assert isinstance(result, Presented)
        self.presentations.append(result)
        if self.fail_open:
            raise ValueError("opening action rolled back")

    async def accept(self, event: ScreenResultEvent[str]) -> None:
        assert event.context.root is self._screen_require_root()
        assert event.context.scope is self._screen_flow.scope
        event.use(Selection).value = event.value
        if self.fail_callback:
            raise ValueError("result not accepted")
        if self.finish_in_callback:
            self.complete(event, event.value)

    async def cancelled_child(self, cancellation: Cancelled) -> None:
        self.cancelled.append(cancellation)


def _child_stage(parent: Parent, staged: StagedUI[Any]) -> StagedUI[Screen[str]]:
    assert parent.presented is not None
    return StagedUI(parent.presented, client=staged._client, user_id=1, interaction=staged.interaction)


async def test_child_result_uses_fresh_parent_authority_and_independent_session() -> None:
    parent = Parent()
    async with sd.testing.stage(parent) as staged:
        await staged.press("Open")
        child = _child_stage(parent, staged)
        assert parent.child.parent is parent
        assert parent.session is not parent.child.session
        await child.press("Choose")
        assert staged.has_text("chosen")
        assert parent.child.outcome == Completed("chosen")
        assert await parent.child.wait() == Completed("chosen")
        assert parent.child.closed == [Completed("chosen")]
        assert not staged.root.finished
        assert child.root.finished


async def test_rollback_and_failed_callback_leave_child_retryable() -> None:
    parent = Parent()
    async with sd.testing.stage(parent) as staged:
        await staged.press("Open")
        child = _child_stage(parent, staged)
        parent.child.fail = True
        await child.press("Choose")
        assert parent.child.outcome is None
        assert not child.root.finished
        parent.child.fail = False
        parent.fail_callback = True
        await child.press("Choose")
        assert staged.has_text("Waiting")
        assert parent.child.outcome is None
        assert not child.root.finished
        parent.fail_callback = False
        await child.press("Choose")
        assert await parent.child.wait() == Completed("chosen")


@pytest.mark.parametrize("explicit", [True, False])
async def test_child_cancellation_notifies_once(explicit: bool) -> None:
    parent = Parent()
    async with sd.testing.stage(parent) as staged:
        await staged.press("Open")
        child = _child_stage(parent, staged)
        if explicit:
            await child.press("Cancel")
            expected = Cancelled(ScreenCancelReason.USER)
        else:
            await staged.root.finish()
            expected = Cancelled(ScreenCancelReason.PARENT_CLOSED)
        assert await parent.child.wait() == expected
        assert parent.cancelled == [expected]
        assert parent.child.closed == [expected]
        assert child.root.finished


async def test_opening_rollback_closes_delivered_child() -> None:
    parent = Parent()
    parent.fail_open = True
    async with sd.testing.stage(parent) as staged:
        await staged.press("Open")
        with anyio.fail_after(2):
            assert await parent.child.wait() == Cancelled(ScreenCancelReason.CLOSED)
        assert parent.presented is not None and parent.presented.root.finished
        assert not staged.root.finished


async def test_stale_and_foreign_action_events_cannot_complete_screen() -> None:
    captured: list[ActionEvent] = []

    class Capture(Parent):
        @override
        async def open(self, event: PressEvent) -> None:
            captured.append(event)
            await super().open(event)
            with pytest.raises(RuntimeError, match="current action"):
                self.child.complete(event, "invalid")

    screen = Capture()
    async with sd.testing.stage(screen) as staged:
        await staged.press("Open")
        with pytest.raises(RuntimeError, match="current action"):
            screen.complete(captured[0], "stale")
        assert screen.outcome is None and screen.child.outcome is None


async def test_parent_closure_during_child_load_fails_closed() -> None:
    loading, release = anyio.Event(), anyio.Event()

    class SlowChoice(Choice):
        @override
        async def on_load(self) -> None:
            loading.set()
            await release.wait()

    parent = Parent()
    parent.child = SlowChoice()
    async with sd.testing.stage(parent) as staged:
        with anyio.fail_after(2):
            async with anyio.create_task_group() as tasks:
                tasks.start_soon(staged.press, "Open")
                await loading.wait()
                tasks.start_soon(staged.root.finish)
                while not staged.root.finished:
                    await anyio.sleep(0)
                release.set()
            assert isinstance(await parent.child.wait(), Cancelled)
        assert parent.presented is None
        assert parent.cancelled == []
        assert parent.child._screen_require_root().finished


class ReopeningParent(Screen[str]):
    """Opens a fresh Choice on every press; Choice's session admits one at a time."""

    policy = ResponseSpec(session=SessionSpec("reopening-parent"))

    @override
    def setup(self) -> None:
        self.children: list[Choice] = []
        self.fail_open = False

    @override
    def render(self) -> ui.LayoutNode[ComponentsV2Target, Request]:
        return ui.actions(ui.action("Open", self.open, key="open"), key="actions", overflow="menu")

    async def open(self, event: PressEvent) -> None:
        child = Choice()
        result = await self.open_child(event, child, on_result=self.accept)
        assert isinstance(result, Presented)
        self.children.append(child)
        if self.fail_open:
            raise ValueError("opening action rolled back")

    async def accept(self, event: ScreenResultEvent[str]) -> None:
        pass


async def test_a_rolled_back_open_leaves_the_existing_child_open() -> None:
    parent = ReopeningParent()
    async with sd.testing.stage(parent) as staged:
        await staged.press("Open")
        first = parent.children[0]
        parent.fail_open = True
        await staged.press("Open")
        await anyio.sleep(0)

        assert first.outcome is None
        assert first._screen_require_root() in tuple(staged.root._lifetime.roots())
