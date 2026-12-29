"""Components created in render keep their state and follow their arguments."""

from typing import override

import pytest

import squid_ui as ui
from squid_ui.runtime import ComponentRuntime


class Counter(ui.Component):
    name: str
    step: int = 1
    count: int = ui.state(0)

    @override
    def render(self) -> ui.LayoutNode:
        return ui.paragraph(f"{self.name} {self.count} by {self.step}")


class Counters(ui.Component):
    names: tuple[str, ...] = ui.state(("x", "y"))
    step: int = ui.state(1)

    @override
    def render(self) -> ui.LayoutNode:
        return ui.stack(*(Counter(name, step=self.step).keyed(name) for name in self.names))


def _live(runtime: ComponentRuntime) -> dict[str, Counter]:
    return {child.name: child for child in runtime.components.values() if isinstance(child, Counter)}


def test_a_child_keeps_state_until_a_delivered_render_leaves_it_out() -> None:
    parent = Counters()
    runtime = ComponentRuntime(parent)
    runtime.commit(runtime.prepare())
    x = _live(runtime)["x"]
    x.count = 3

    parent.names, parent.step = ("y", "x"), 5
    candidate = runtime.prepare(reuse_committed=True)
    (stack,) = candidate.tree.nodes
    assert isinstance(stack, ui.semantic.Stack)
    assert [
        ui.stack(*child.children) for child in stack.children if isinstance(child, ui.semantic.ComponentPlacement)
    ] == [
        ui.stack(ui.paragraph("y 0 by 5")),
        ui.stack(ui.paragraph("x 3 by 5")),
    ]
    runtime.commit(candidate)
    assert _live(runtime)["x"] is x
    assert not runtime.dirty

    for names in (("y",), ("y", "x")):
        parent.names = names
        runtime.commit(runtime.prepare())
    assert _live(runtime)["x"].count == 0


def test_a_discarded_render_restores_arguments() -> None:
    parent = Counters()
    runtime = ComponentRuntime(parent)
    runtime.commit(runtime.prepare())
    x = _live(runtime)["x"]
    parent.step = 9
    candidate = runtime.prepare()
    assert x.step == 9
    runtime.discard(candidate)
    assert x.step == 1


def test_arguments_are_checked_and_belong_to_the_creator() -> None:
    with pytest.raises(TypeError, match=r"Counter\(\): missing a required argument: 'name'"):
        Counter()  # type: ignore
    with pytest.raises(AttributeError, match="only whoever creates the component"):
        Counter("x").step = 2


def test_a_parent_cannot_read_a_child_it_creates_in_render() -> None:
    class Peeks(ui.Component):
        @override
        def render(self) -> ui.LayoutNode:
            return ui.paragraph(str(Counter("x").count))

    with pytest.raises(AttributeError, match=r"Counter\.count is not available"):
        ComponentRuntime(Peeks()).prepare()
