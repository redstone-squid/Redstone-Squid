"""Closing a runtime ends rendering without preventing cleanup or inspection."""

import gc
import weakref
from typing import override

import pytest

import squid_ui as ui
from squid_ui.context_keys import ContextKey
from squid_ui.ext.discord import DISCORD_V2_DPY27
from squid_ui.runtime import ComponentRuntime


class Panel(ui.Component):
    @override
    def render(self) -> ui.LayoutNode:
        return ui.paragraph("panel")


@pytest.mark.parametrize("terminal", [False, True])
def test_closed_runtime_rejects_new_work_without_changing_retained_state(terminal: bool) -> None:
    key = ContextKey[str]("label")
    panel = Panel()
    runtime = ComponentRuntime(panel, context={key: "before"})
    candidate = runtime.prepare()
    assert not runtime.closed
    runtime.finish()
    assert runtime.closed
    assert candidate.settled

    with pytest.raises(RuntimeError, match="runtime is closed"):
        runtime.prepare(terminal=terminal)
    with pytest.raises(RuntimeError, match="runtime is closed"):
        runtime.set_context(key, "after")
    with pytest.raises(RuntimeError, match="runtime is closed"):
        runtime.claim(panel)
    with pytest.raises(ui.LayoutInvariantError, match="already settled"):
        runtime.commit(candidate)
    with pytest.raises(AttributeError):
        runtime.closed = False  # type: ignore  # Verify runtime rejection as well as the read-only annotation.
    assert runtime.context[key] == "before"
    assert runtime.components == {}
    assert runtime._cache.pending_atomic_resources() == ()


@pytest.mark.parametrize("fail", [False, True])
def test_finish_is_final_and_reentrant_even_when_an_unmount_hook_fails(fail: bool) -> None:
    events: list[str] = []

    class ClosingPanel(Panel):
        @override
        def on_unmount(self) -> None:
            assert runtime.closed
            events.append("unmount")
            runtime.finish()
            runtime.invalidate(self)
            if fail:
                raise ValueError("unmount failed")

    panel = ClosingPanel()
    runtime = ComponentRuntime(panel, on_invalidate=lambda: events.append("invalidated"))
    runtime.commit(runtime.prepare())
    if fail:
        with pytest.raises(ExceptionGroup, match="lifecycle hooks"):
            runtime.finish()
    else:
        runtime.finish()
    runtime.finish()
    runtime.invalidate()
    assert events == ["unmount"]
    assert runtime.closed
    assert runtime.components == {}
    assert runtime.subscriptions.subscribed_addresses == ()

    replacement = ComponentRuntime(panel)
    replacement.commit(replacement.prepare())
    runtime.finish()
    assert not replacement.closed
    assert replacement.components == {"$": panel}
    # Avoid repeating the deliberately failing hook in the replacement runtime.
    if fail:
        with pytest.raises(ExceptionGroup, match="lifecycle hooks"):
            replacement.finish()
    else:
        replacement.finish()


async def test_service_waits_remain_available_after_closure() -> None:
    runtime = ComponentRuntime(Panel())
    runtime.commit(runtime.prepare())
    runtime.finish()
    runtime.check_service_wait()
    await runtime.wait_services_ready()
    await runtime.wait_services()
    await runtime.wait_services(allow_reentry=True)
    assert runtime.closed


def test_finish_releases_live_planning_generations() -> None:
    class Receiver:
        async def handle(self, event: ui.PressEvent) -> None:
            pass

    runtime = ComponentRuntime(Panel())
    receiver = Receiver()
    reference = weakref.ref(receiver)
    document = ui.Document((ui.actions(ui.action("Run", receiver.handle, key="run"), key="actions", overflow="menu"),))
    result = ui.planning.plan(document, target=DISCORD_V2_DPY27, session=runtime.presentation)
    runtime.presentation.apply_updates(result.session_updates)
    del result, document, receiver
    gc.collect()
    assert reference() is not None
    runtime.finish()
    gc.collect()
    assert reference() is None
    assert runtime.presentation.retained_composition is None


async def test_closed_runtime_never_starts_a_load_hook() -> None:
    class UnloadedPanel(Panel):
        @override
        async def on_load(self) -> None:
            pytest.fail("closed runtime started a component load")

    runtime = ComponentRuntime(UnloadedPanel())
    runtime.finish()
    with pytest.raises(RuntimeError, match="runtime is closed"):
        await runtime.load()


async def test_finishing_during_load_releases_the_batch_and_leaves_the_component_retryable() -> None:
    class ClosingPanel(Panel):
        @override
        async def on_load(self) -> None:
            runtime.finish()

    panel = ClosingPanel()
    runtime = ComponentRuntime(panel)
    with pytest.raises(RuntimeError, match="closed"):
        await runtime.load()
    assert not panel._loaded
    assert runtime.preparation.latest.components == ()
    assert runtime.preparation.reports == {}
    replacement = ComponentRuntime(panel)
    replacement.commit(await replacement.load())
    assert panel._loaded
    replacement.finish()


@pytest.mark.parametrize("hook", ["mount", "show", "hide", "unmount"])
@pytest.mark.parametrize("incremental", [False, True])
def test_finishing_from_delivery_hooks_settles_only_started_lifetimes(hook: str, incremental: bool) -> None:
    events: list[tuple[str, str]] = []
    closed_at: int | None = None

    class Child(Panel):
        def __init__(self, label: str) -> None:
            self.label = label

        def record(self, action: str, name: str) -> None:
            nonlocal closed_at
            events.append((action, name))
            if self.label == "trigger" and action == hook and closed_at is None:
                closed_at = len(events)
                runtime.finish()

        @override
        def on_mount(self) -> None:
            self.record("mount", self.label)

        @override
        def on_show(self, placement: str) -> None:
            self.record("show", placement)

        @override
        def on_hide(self, placement: str) -> None:
            self.record("hide", placement)

        @override
        def on_unmount(self) -> None:
            self.record("unmount", self.label)

    class Screen(Panel):
        children_shown: bool = ui.state(False)

        @override
        def render(self) -> ui.LayoutNode:
            if self.children_shown:
                if incremental:
                    return ui.stack(trigger.keyed("a"), sibling.keyed("b"))
                return ui.stack(trigger.keyed("a"), sibling.keyed("b"), trigger.keyed("c"))
            return ui.paragraph("closed")

    trigger, sibling, screen = Child("trigger"), Child("sibling"), Screen()

    class Root(Panel):
        @override
        def render(self) -> ui.LayoutNode:
            return ui.stack(screen)

    runtime = ComponentRuntime(Root())
    runtime.commit(runtime.prepare())
    screen.children_shown = True
    if not incremental:
        runtime.invalidate()
    candidate = runtime.prepare(reuse_committed=True)
    assert runtime._cache.can_apply_delta(candidate.tree) is incremental
    assert runtime.commit(candidate) is None
    if hook in {"hide", "unmount"}:
        screen.children_shown = False
        if not incremental:
            runtime.invalidate()
        assert runtime.commit(runtime.prepare(reuse_committed=True)) is None

    assert closed_at is not None
    assert all(action in {"hide", "unmount"} for action, _ in events[closed_at:])
    for opened, closed in (("mount", "unmount"), ("show", "hide")):
        started = [name for action, name in events if action == opened]
        ended = [name for action, name in events if action == closed]
        assert sorted(started) == sorted(ended)
        assert len(started) == len(set(started))

    assert runtime.closed
    assert not runtime.components and not runtime.visible_components
    assert runtime.queries.read() == ()
    assert runtime.subscriptions.subscribed_addresses == ()
    assert runtime._cache.committed is None
    assert trigger._runtime is sibling._runtime is screen._runtime is None
