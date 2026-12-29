"""Direct and keyed children share expansion, caching, and ownership semantics."""

from typing import override

import pytest

import squid_ui as ui
from squid_ui.paths import ROOT
from squid_ui.runtime import ComponentRuntime
from squid_ui.runtime.expansion import render_component_tree
from squid_ui.testing import keys, texts


class Counter(ui.Component):
    value: int = ui.state(0)

    @override
    def setup(self) -> None:
        self.events: list[str] = []

    @override
    def render(self) -> ui.LayoutNode:
        return ui.section(
            ui.paragraph(str(self.value)),
            ui.actions(ui.action("Increment", self.increment, key="increment"), key="actions", overflow="menu"),
        )

    async def increment(self, _event: ui.PressEvent) -> None:
        self.value += 1

    @override
    def on_mount(self) -> None:
        self.events.append("mount")

    @override
    def on_unmount(self) -> None:
        self.events.append("unmount")


class Parent(ui.Component):
    initial: tuple[ui.LayoutNode, ...]
    children: tuple[ui.LayoutNode, ...] = ui.state((), opaque=True)

    @override
    def setup(self) -> None:
        self.children = self.initial

    @override
    def render(self) -> ui.LayoutNode:
        return ui.section(*self.children)


def _commit(runtime: ComponentRuntime) -> None:
    runtime.commit(runtime.prepare(reuse_committed=True))


@pytest.mark.parametrize("explicit", [False, True])
def test_reordering_retains_namespaces_state_and_mounts(explicit: bool) -> None:
    first, second = Counter(), Counter()
    children = (first.keyed("first"), second.keyed("second")) if explicit else (first, second)
    parent = Parent(children)
    runtime = ComponentRuntime(parent)
    before_render = runtime.prepare()
    before = before_render.tree
    runtime.commit(before_render)
    paths = {component: path for path, component in before.components.items()}

    first.value = 3
    parent.children = tuple(reversed(children))
    after_render = runtime.prepare(reuse_committed=True)
    after = after_render.tree
    runtime.commit(after_render)

    assert texts(after.nodes) == ["0", "3"]
    assert {component: path for path, component in after.components.items()} == paths
    assert set(keys(after.nodes)) == set(keys(before.nodes))
    assert first.events == second.events == ["mount"]

    # A dirty child can be spliced after the parent reordered its layout.
    first.value = 4
    updated_render = runtime.prepare(reuse_committed=True)
    updated = updated_render.tree
    assert texts(updated.nodes) == ["0", "4"]
    runtime.commit(updated_render)

    parent.children = (children[0],)
    _commit(runtime)
    assert first.events == ["mount"]
    assert second.events == ["mount", "unmount"]


def test_a_new_instance_at_the_same_key_gets_its_own_state_and_lifecycle() -> None:
    old, new = Counter(), Counter()
    old.value = 7
    parent = Parent((old.keyed("editor"),))
    runtime = ComponentRuntime(parent)
    _commit(runtime)

    parent.children = (new.keyed("editor"),)
    replacement_render = runtime.prepare(reuse_committed=True)
    replacement = replacement_render.tree
    runtime.commit(replacement_render)

    assert replacement.components[ROOT.child("editor")] is new
    assert texts(replacement.nodes) == ["0"]
    assert old.events == ["mount", "unmount"]
    assert new.events == ["mount"]


def test_duplicate_keys_are_rejected_across_nested_containers() -> None:
    parent = Parent((Counter().keyed("same"), ui.section(Counter().keyed("same"))))
    with pytest.raises(ui.LayoutInvariantError, match="duplicate Boundary key"):
        render_component_tree(parent)


def test_direct_cycles_are_rejected() -> None:
    parent = Parent(())
    parent.children = (parent,)
    with pytest.raises(ui.LayoutInvariantError, match="embedding cycle"):
        render_component_tree(parent)


def test_shared_placements_update_together_and_mount_once() -> None:
    child = Counter()
    parent = Parent((child.keyed("first"), child.keyed("second")))
    runtime = ComponentRuntime(parent)
    _commit(runtime)
    assert child.events == ["mount"]
    child.value = 5
    assert texts(runtime.prepare(reuse_committed=True).tree.nodes) == ["5", "5"]
    _commit(runtime)

    parent.children = (child.keyed("second"),)
    _commit(runtime)
    assert child.events == ["mount"]
    child.value = 6
    assert texts(runtime.prepare(reuse_committed=True).tree.nodes) == ["6"]
    _commit(runtime)
    runtime.finish()
    assert child.events == ["mount", "unmount"]
    assert child._runtime is None


def test_instances_cannot_be_claimed_by_two_runtimes() -> None:
    child = Counter()
    first = ComponentRuntime(Parent((child,)))
    second = ComponentRuntime(Parent((child,)))
    candidate = first.prepare()
    with pytest.raises(ui.LayoutInvariantError, match="multiple runtimes"):
        second.prepare()
    assert child._runtime is first
    first.discard(candidate)
    _commit(second)
    assert child._runtime is second
    second.finish()
    first.finish()


def test_failed_prepare_preserves_previous_candidate_and_releases_new_claims() -> None:
    existing, available, foreign = Counter(), Counter(), Counter()
    parent = Parent((existing,))
    runtime = ComponentRuntime(parent)
    candidate = runtime.prepare()
    other = ComponentRuntime(Parent((foreign,)))
    _commit(other)
    parent.children = (available, foreign)
    with pytest.raises(ui.LayoutInvariantError, match="multiple runtimes"):
        runtime.prepare()
    assert available._runtime is None
    assert foreign._runtime is other
    runtime.commit(candidate)
    assert existing.events == ["mount"]
    runtime.finish()
    other.finish()
