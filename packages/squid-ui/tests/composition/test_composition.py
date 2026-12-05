"""Direct and keyed children share expansion, caching, and ownership semantics."""

from typing import override

import pytest

import squid_ui as ui
from squid_ui.content.entity import EntityType
from squid_ui.runtime import ComponentRuntime
from squid_ui.runtime.expansion import render_component_tree
from squid_ui.selectors import query, select
from squid_ui.testing import find_all, keys, render_index, texts


class Counter(ui.Component):
    value: int = ui.state(0)

    def __init__(self) -> None:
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
    children: tuple[ui.LayoutNode, ...] = ui.state((), opaque=True)

    def __init__(self, *children: ui.LayoutNode) -> None:
        self.children = children

    @override
    def render(self) -> ui.LayoutNode:
        return ui.section(*self.children)


def _commit(runtime: ComponentRuntime) -> None:
    runtime.commit(runtime.prepare(reuse_committed=True))


@pytest.mark.parametrize("explicit", [False, True])
def test_reordering_retains_namespaces_state_and_mounts(explicit: bool) -> None:
    first, second = Counter(), Counter()
    children = (first.keyed("first"), second.keyed("second")) if explicit else (first, second)
    parent = Parent(*children)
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


def test_embedded_pickers_get_distinct_keys() -> None:
    class Picker(ui.Component):
        @override
        def render(self) -> ui.LayoutNode:
            return ui.entity_picker(key="who", entity_type=EntityType.USER, on_change=self.pick)

        async def pick(self, _event: ui.EntityEvent) -> None:
            pass

    tree = render_component_tree(Parent(Picker().keyed("a"), Picker().keyed("b")))

    assert [picker.key for picker in find_all(tree.nodes, ui.semantic.EntityPicker)] == ["a.who", "b.who"]


def test_keyed_reference_does_not_change_direct_placement() -> None:
    child = Counter()
    before = render_index(Parent(child))
    direct_namespace = query(before, select(child)).one().qualified_key
    reference = child.keyed(42)
    assert reference.component is child
    assert reference.key == "42"
    assert child.keyed("other").component is child
    after = render_index(Parent(child))
    assert query(after, select(child)).one().qualified_key == direct_namespace


def test_a_new_instance_at_the_same_key_gets_its_own_state_and_lifecycle() -> None:
    old, new = Counter(), Counter()
    old.value = 7
    parent = Parent(old.keyed("editor"))
    runtime = ComponentRuntime(parent)
    _commit(runtime)

    parent.children = (new.keyed("editor"),)
    replacement_render = runtime.prepare(reuse_committed=True)
    replacement = replacement_render.tree
    runtime.commit(replacement_render)

    assert replacement.components["editor"] is new
    assert texts(replacement.nodes) == ["0"]
    assert old.events == ["mount", "unmount"]
    assert new.events == ["mount"]


def test_direct_child_discovery_defers_until_loaded() -> None:
    child = Counter()
    runtime = ComponentRuntime(Parent(child))
    discovery = runtime.prepare(defer=lambda component: component is child, reuse_committed=True).tree
    assert discovery.deferred == (child,)
    assert texts(discovery.nodes) == []

    child.value = 5
    delivered_render = runtime.prepare(reuse_committed=True)
    delivered = delivered_render.tree
    runtime.commit(delivered_render)
    assert texts(delivered.nodes) == ["5"]
    assert child.events == ["mount"]


@pytest.mark.parametrize("key", ["", "contains.dot"])
def test_invalid_explicit_keys_are_rejected(key: str) -> None:
    with pytest.raises(ValueError, match="Boundary key"):
        Counter().keyed(key)


def test_duplicate_keys_are_rejected_across_nested_containers() -> None:
    parent = Parent(Counter().keyed("same"), ui.section(Counter().keyed("same")))
    with pytest.raises(ui.LayoutInvariantError, match="duplicate Boundary key"):
        render_component_tree(parent)


def test_repeated_direct_children_need_explicit_placement_keys() -> None:
    child = Counter()
    with pytest.raises(ui.LayoutInvariantError, match="duplicate Boundary key"):
        render_component_tree(Parent(child, child))


def test_direct_cycles_are_rejected() -> None:
    parent = Parent()
    parent.children = (parent,)
    with pytest.raises(ui.LayoutInvariantError, match="embedding cycle"):
        render_component_tree(parent)


def test_component_can_return_a_child_without_a_container() -> None:
    child = Counter()

    class Wrapper(ui.Component):
        @override
        def render(self) -> ui.LayoutNode:
            return child

    assert texts(render_component_tree(Wrapper()).nodes) == ["0"]


def test_shared_placements_update_together_and_mount_once() -> None:
    child = Counter()
    parent = Parent(child.keyed("first"), child.keyed("second"))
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


def test_shared_placements_render_and_cache_their_own_contexts() -> None:
    label = ui.ContextKey[str]("label")

    class Reader(Counter):
        @override
        def render(self) -> ui.LayoutNode:
            return ui.paragraph(f"{self.inject(label)}:{self.value}")

    class Provider(Parent):
        caption: str = ui.state("")

        def __init__(self, caption: str, child: ui.Component) -> None:
            super().__init__(child)
            self.caption = caption

        @override
        def render(self) -> ui.LayoutNode:
            self.provide(label, self.caption)
            return super().render()

    reader = Reader()
    branch = Parent(reader)
    first, second = Provider("one", branch), Provider("two", branch)
    runtime = ComponentRuntime(Parent(first, second))
    _commit(runtime)
    assert reader.events == ["mount"]
    reader.value = 3
    assert texts(runtime.prepare(reuse_committed=True).tree.nodes) == ["one:3", "two:3"]
    _commit(runtime)
    first.caption = "changed"
    assert texts(runtime.prepare(reuse_committed=True).tree.nodes) == ["changed:3", "two:3"]
    _commit(runtime)
    runtime.invalidate(reader)
    assert texts(runtime.prepare(reuse_committed=True).tree.nodes) == ["changed:3", "two:3"]
    runtime.finish()
    assert reader.events == ["mount", "unmount"]


def test_discarding_a_placement_removal_keeps_the_instance_mounted() -> None:
    child = Counter()
    parent = Parent(child.keyed("one"), child.keyed("two"))
    runtime = ComponentRuntime(parent)
    _commit(runtime)
    parent.children = ()
    runtime.discard(runtime.prepare(reuse_committed=True))
    assert child._runtime is runtime
    assert child.events == ["mount"]
    runtime.finish()
    assert child.events == ["mount", "unmount"]


def test_instances_cannot_be_claimed_by_two_runtimes() -> None:
    child = Counter()
    first = ComponentRuntime(Parent(child))
    second = ComponentRuntime(Parent(child))
    candidate = first.prepare()
    with pytest.raises(ui.LayoutInvariantError, match="multiple runtimes"):
        second.prepare()
    assert child._runtime is first
    first.discard(candidate)
    _commit(second)
    assert child._runtime is second
    second.finish()
    first.finish()


def test_adding_and_removing_alias_placements_does_not_restart_lifecycle() -> None:
    child = Counter()
    branch = Parent(child.keyed("one"))
    runtime = ComponentRuntime(Parent(branch))
    _commit(runtime)
    branch.children = (child.keyed("two"),)
    _commit(runtime)
    branch.children = (child.keyed("two"), child.keyed("three"))
    _commit(runtime)
    assert child.events == ["mount"]
    child.value = 8
    assert texts(runtime.prepare(reuse_committed=True).tree.nodes) == ["8", "8"]
    _commit(runtime)
    branch.children = ()
    _commit(runtime)
    assert child.events == ["mount", "unmount"]
    assert child._runtime is None


def test_new_placement_observes_shared_state_written_by_a_mount_hook() -> None:
    child = Counter()
    parent = Parent(child.keyed("first"))
    runtime = ComponentRuntime(parent)
    _commit(runtime)

    class Writer(Parent):
        @override
        def on_mount(self) -> None:
            child.value = 9

    parent.children = (child.keyed("first"), child.keyed("second"), Writer())
    _commit(runtime)
    assert runtime.dirty
    updated_render = runtime.prepare(reuse_committed=True)
    updated = updated_render.tree
    assert texts(updated.nodes) == ["9", "9"]
    runtime.commit(updated_render)
    runtime.finish()


def test_state_changes_reach_placements_in_a_superseded_candidate() -> None:
    child = Counter()
    parent = Parent(child.keyed("one"))
    runtime = ComponentRuntime(parent)
    _commit(runtime)
    parent.children = (child.keyed("one"), child.keyed("two"))
    runtime.prepare(reuse_committed=True)
    child.value = 4
    replacement_render = runtime.prepare(reuse_committed=True)
    replacement = replacement_render.tree
    assert texts(replacement.nodes) == ["4", "4"]
    runtime.commit(replacement_render)
    runtime.finish()


def test_failed_prepare_preserves_previous_candidate_and_releases_new_claims() -> None:
    existing, available, foreign = Counter(), Counter(), Counter()
    parent = Parent(existing)
    runtime = ComponentRuntime(parent)
    candidate = runtime.prepare()
    other = ComponentRuntime(Parent(foreign))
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
