"""Cache reconciliation must preserve changes that happen around delivery."""

from typing import override

import pytest

import squid_ui as ui
from squid_ui import testing
from squid_ui.runtime import ComponentRuntime


class Counter(ui.Component):
    value: int = ui.state(0)

    @override
    def render(self) -> ui.LayoutNode:
        return ui.paragraph(str(self.value))


class MountingCounter(Counter):
    @override
    def on_mount(self) -> None:
        self.value += 1


class Switch(ui.Component):
    shown: bool = ui.state(False)

    def __init__(self, child: ui.Component) -> None:
        self.child = child

    @override
    def render(self) -> ui.LayoutNode:
        return self.child.keyed("child") if self.shown else ui.paragraph("hidden")


class Root(ui.Component):
    def __init__(self, *children: ui.Component) -> None:
        self.children = children

    @override
    def render(self) -> ui.LayoutNode:
        return ui.section(*(child.keyed(str(index)) for index, child in enumerate(self.children)))


def commit(runtime: ComponentRuntime, *, incremental: bool = True) -> None:
    if not incremental:
        runtime.invalidate()
    runtime.commit(runtime.prepare(reuse_committed=True))


@pytest.mark.parametrize("incremental", [False, True])
def test_new_child_mount_writes_survive_cache_reconciliation(incremental: bool) -> None:
    child = MountingCounter()
    switch = Switch(child)
    runtime = ComponentRuntime(Root(switch, Counter()))
    commit(runtime)

    switch.shown = True
    commit(runtime, incremental=incremental)

    assert runtime.dirty
    assert child.value == 1
    refreshed_render = runtime.prepare(reuse_committed=True)
    refreshed = refreshed_render.tree
    assert testing.texts(refreshed.nodes) == ["1", "0"]
    runtime.commit(refreshed_render)
    assert not runtime.dirty


@pytest.mark.parametrize("incremental", [False, True])
def test_removed_child_hook_invalidates_a_retained_sibling(incremental: bool) -> None:
    sibling = Counter()

    class Child(Counter):
        @override
        def on_unmount(self) -> None:
            sibling.value += 1

    switch = Switch(Child())
    switch.shown = True
    runtime = ComponentRuntime(Root(switch, sibling))
    commit(runtime)

    switch.shown = False
    commit(runtime, incremental=incremental)

    assert runtime.dirty
    assert testing.texts(runtime.prepare(reuse_committed=True).tree.nodes) == ["hidden", "1"]


def test_failed_render_keeps_state_invalidation_until_retry() -> None:
    class Unstable(Counter):
        fail = False  # Plain, so restoring it does not invalidate the render again.
        label: str = ui.state("initial")

        @override
        def render(self) -> ui.LayoutNode:
            if self.fail:
                message = "render failed"
                raise ValueError(message)
            return ui.paragraph(f"{self.label}:{self.value}")

    child = Unstable()
    runtime = ComponentRuntime(Root(child))
    commit(runtime)
    child.fail = True
    child.label = "changed"
    with pytest.raises(ValueError, match="render failed"):
        runtime.prepare(reuse_committed=True)

    child.fail = False
    assert testing.texts(runtime.prepare(reuse_committed=True).tree.nodes) == ["changed:0"]


def test_deferred_discovery_can_expand_the_child_on_retry() -> None:
    child = Counter()
    runtime = ComponentRuntime(Root(child))
    discovery_render = runtime.prepare(defer=lambda component: component is child, reuse_committed=True)
    discovery = discovery_render.tree
    assert discovery.deferred == (child,)
    with pytest.raises(ui.LayoutInvariantError, match="discovery render"):
        runtime.commit(discovery_render)

    child.value = 3
    complete = runtime.prepare(reuse_committed=True).tree
    assert not complete.deferred
    assert testing.texts(complete.nodes) == ["3"]


@pytest.mark.parametrize("nested", [False, True])
async def test_new_atomic_resource_suspends_without_accepting_an_old_render(nested: bool) -> None:
    class Model(ui.Reactive):
        shown: bool = ui.state(False)

    model = Model()

    class Detail(ui.Component):
        @ui.resource(pending=ui.resources.PendingMode.ATOMIC)
        async def content(self) -> str:
            return "detail"

        @override
        def render(self) -> ui.LayoutNode:
            return ui.paragraph(self.content.value if model.shown else "overview")

    detail = Detail()
    runtime = ComponentRuntime(Root(detail) if nested else detail)
    commit(runtime)
    model.shown = True
    pending_render = runtime.prepare(reuse_committed=True)
    pending = pending_render.tree
    assert pending.suspended
    assert pending.async_bindings == (detail.content,)
    with pytest.raises(ui.errors.LayoutInvariantError, match="discovery"):
        runtime.commit(pending_render)
    await detail.content.resolve()
    ready_render = runtime.prepare(reuse_committed=True)
    ready = ready_render.tree
    assert not ready.suspended
    assert testing.texts(ready.nodes) == ["detail"]
    runtime.commit(ready_render)


async def test_initial_atomic_suspension_reuses_completed_ancestor_render() -> None:
    class Detail(ui.Component):
        @ui.resource(pending=ui.resources.PendingMode.ATOMIC)
        async def content(self) -> str:
            return "detail"

        @override
        def render(self) -> ui.LayoutNode:
            return ui.paragraph(self.content.value)

    class CountingRoot(Root):
        renders = 0

        @override
        def render(self) -> ui.LayoutNode:
            self.renders += 1
            return super().render()

    detail = Detail()
    root = CountingRoot(detail)
    runtime = ComponentRuntime(root)
    assert runtime.prepare(reuse_committed=True).tree.suspended
    await detail.content.resolve()
    ready_render = runtime.prepare(reuse_committed=True)
    ready = ready_render.tree
    assert testing.texts(ready.nodes) == ["detail"]
    assert root.renders == 1
    runtime.commit(ready_render)


async def test_suspended_candidate_observes_reads_from_completed_siblings() -> None:
    class Model(ui.Reactive):
        value: str = ui.state("old")

    model = Model()

    class Summary(ui.Component):
        @override
        def render(self) -> ui.LayoutNode:
            return ui.paragraph(model.value)

    class Detail(ui.Component):
        @ui.resource(pending=ui.resources.PendingMode.ATOMIC)
        async def content(self) -> str:
            return "detail"

        @override
        def render(self) -> ui.LayoutNode:
            return ui.paragraph(self.content.value)

    detail = Detail()
    runtime = ComponentRuntime(Root(Summary(), detail))
    suspended = runtime.prepare(reuse_committed=True)
    assert suspended.tree.suspended

    model.value = "new"
    await detail.content.resolve()
    ready = runtime.prepare(reuse_committed=True)

    assert suspended.settled
    assert testing.texts(ready.tree.nodes) == ["new", "detail"]
    runtime.commit(ready)
    runtime.finish()


async def test_suspended_full_render_cannot_backdate_completed_siblings_to_old_content() -> None:
    class Detail(ui.Component):
        shown = False

        @ui.resource(pending=ui.resources.PendingMode.ATOMIC)
        async def content(self) -> str:
            return "detail"

        @override
        def render(self) -> ui.LayoutNode:
            return ui.paragraph(self.content.value if self.shown else "overview")

    sibling = Counter()
    detail = Detail()
    runtime = ComponentRuntime(Root(sibling, detail))
    commit(runtime)
    sibling.value = 1
    detail.shown = True
    runtime.invalidate()
    assert runtime.prepare(reuse_committed=True).tree.suspended
    await detail.content.resolve()
    ready_render = runtime.prepare(reuse_committed=True)
    ready = ready_render.tree
    assert testing.texts(ready.nodes) == ["1", "detail"]
    runtime.commit(ready_render)


@pytest.mark.parametrize("discard", [False, True])
def test_speculative_snapshots_cannot_backdate_to_the_delivered_tree(discard: bool) -> None:
    counter = Counter()
    runtime = ComponentRuntime(counter)
    commit(runtime)

    counter.value = 1
    pending = runtime.prepare(reuse_committed=True)
    assert testing.texts(pending.tree.nodes) == ["1"]
    if discard:
        runtime.discard(pending)

    runtime.invalidate(counter, check_dependencies=True)
    retry = runtime.prepare(reuse_committed=True)
    assert testing.texts(retry.tree.nodes) == ["1"]
    runtime.commit(retry)
    runtime.finish()
