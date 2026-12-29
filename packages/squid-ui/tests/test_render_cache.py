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


async def test_shared_component_resolves_plugins_and_contributions_per_placement() -> None:
    labels = ui.ExtensionPoint[str]("labels")

    class Count(ui.Reactive):
        value = ui.state(0)

        def __init__(self) -> None:
            ui.contribute(labels, "model")

    counts: list[Count] = []

    def counter() -> Count:
        model = ui.use(Count)
        ui.contribute(labels, "counter")
        counts.append(model)
        return model

    class Reader(ui.Component):
        async def increment(self, event: ui.PressEvent) -> None:
            assert event.use(labels) == ("root", "counter", "model", "nested", "counter", "model")
            event.use(counter).value += 1

        @override
        def render(self) -> ui.LayoutNode:
            return ui.stack(
                ui.paragraph(" ".join((*ui.use(labels), str(ui.use(counter).value)))),
                ui.action_row(ui.action(" ".join(ui.use(labels)), self.increment, key="add")),
            )

    shared = Reader()
    nested = Root(shared)
    nested.contribute(labels, "nested")
    nested.install(counter, Count)
    screen = Root(shared, nested)
    screen.contribute(labels, "root")
    screen.install(counter, Count)
    runtime = ComponentRuntime(screen)
    commit(runtime)
    with pytest.raises(RuntimeError, match="before rendering"):
        screen.contribute(labels, "late")
    inner, outer = counts
    await testing.press(screen, "root counter model nested counter model")
    assert inner.value == 1
    candidate = runtime.prepare(reuse_committed=True)
    assert testing.texts(candidate.tree.nodes) == ["root counter model 0", "root counter model nested counter model 1"]
    runtime.discard(candidate)
    outer.value += 2
    assert testing.texts(runtime.prepare(reuse_committed=True).tree.nodes) == [
        "root counter model 2",
        "root counter model nested counter model 1",
    ]
    runtime.finish()
