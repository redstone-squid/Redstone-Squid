"""Render child components as one tree without mixing their controls or state.

Boundary keys qualify each child's local keys: two `inc` controls become `left.inc` and
`right.inc`. Rendering and cache tests check that changes reach the root while unaffected
subtrees keep their committed output.
"""

from typing import override

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

import squid_ui as sl
import squid_ui.ext.discord as sd
from squid_ui import Component, ContextKey, PressEvent, state
from squid_ui.authoring.semantic import (
    Document,
    LayoutNode,
)
from squid_ui.content.assets import Asset, InlineAsset
from squid_ui.errors import LayoutInvariantError
from squid_ui.ext.discord import Everyone, MessageRoot
from squid_ui.ext.discord.primitives import (
    Boundary,
    Button,
    Heading,
    Panel,
    Row,
    Text,
)
from squid_ui.ext.discord.target_types import ComponentsV2Target
from squid_ui.ext.discord.testing import commit_render, interaction_harness, payload_texts
from squid_ui.planning.planner import plan
from squid_ui.runtime.expansion import render_component_tree
from squid_ui.runtime.owner import ComponentRuntime


class Counter(Component[ComponentsV2Target]):
    count: int = state(0)

    def __init__(self, name: str) -> None:
        self.name = name

    @override
    def render(self):
        return [
            Text(f"{self.name}: {self.count}"),
            Row(
                (
                    Button(label="+1", on_click=self.increment, key="inc"),
                    Button(label="?", on_click=self.noop, key="help"),
                )
            ),
        ]

    async def increment(self, event: PressEvent) -> None:
        self.count += 1

    async def noop(self, event: PressEvent) -> None: ...


class Pair(Component[ComponentsV2Target]):
    """Two instances with identical local control keys must receive separate namespaces."""

    def __init__(self) -> None:
        self.left = Counter("left")
        self.right = Counter("right")

    @override
    def render(self):
        return [Heading("Pair"), self.left.keyed("left"), self.right.keyed("right")]


class TestBoundaries:
    async def test_each_instance_answers_only_its_own_control(self):
        pair = Pair()
        message_root = MessageRoot(pair, access=Everyone(), timeout=None)
        commit_render(message_root)

        await message_root.dispatch("left.inc", interaction_harness())

        assert (pair.left.count, pair.right.count) == (1, 0)

        await message_root.dispatch("right.inc", interaction_harness())

        assert (pair.left.count, pair.right.count) == (1, 1)

    def test_controls_are_namespaced_including_every_explicit_key(self):
        message_root = MessageRoot(Pair(), access=Everyone(), timeout=None)
        commit_render(message_root)
        assert set(message_root.snapshot().handler_keys) == {"left.inc", "left.help", "right.inc", "right.help"}


def placed(key: str, *children: LayoutNode[ComponentsV2Target]) -> sl.semantic.ComponentPlacement[ComponentsV2Target]:
    return sl.semantic.ComponentPlacement(tuple(children), key=key.rsplit(".", 1)[-1], placement=key)


class TestRenderCaching:
    @settings(max_examples=20, deadline=None)
    @given(
        st.lists(
            st.tuples(
                st.integers(min_value=0, max_value=3),
                st.integers(min_value=-10, max_value=10),
                st.booleans(),
                st.booleans(),
            ),
            min_size=1,
            max_size=12,
        )
    )
    def test_incremental_tree_and_plan_match_forced_cold_oracle(
        self,
        changes: list[tuple[int, int, bool, bool]],
    ) -> None:
        class Child(Component[ComponentsV2Target]):
            @override
            def render(self) -> Text:
                return Text("child")

        class Leaf(Component[ComponentsV2Target]):
            value: int = state(0)
            wrapped: bool = state(False)
            child_visible: bool = state(False)

            def __init__(self) -> None:
                self.child = Child()

            async def press(self, _event: PressEvent) -> None:
                pass

            @override
            def render(self):
                value = Text(str(self.value))
                body = Panel(children=(value,)) if self.wrapped else value
                child = (self.child.keyed("child"),) if self.child_visible else ()
                return (body, *child, Row((Button("Run", self.press, "run"),)))

        class Root(Component[ComponentsV2Target]):
            def __init__(self) -> None:
                self.leaves = tuple(Leaf() for _ in range(4))
                self.asset = Asset("evidence", "evidence.txt", "text/plain", InlineAsset(b"evidence"))

            @override
            def render(self) -> Document[ComponentsV2Target]:
                children = tuple(leaf.keyed(str(index)) for index, leaf in enumerate(self.leaves))
                return Document(children, (self.asset,), key="oracle")

        root = Root()
        runtime = ComponentRuntime(root)
        runtime.commit(runtime.prepare())

        for index, value, wrapped, child_visible in changes:
            leaf = root.leaves[index]
            leaf.value = value
            leaf.wrapped = wrapped
            leaf.child_visible = child_visible
            optimized_render = runtime.prepare(reuse_committed=True)
            optimized = optimized_render.tree
            cold = render_component_tree(root, runtime=runtime, context=dict(runtime.context))

            assert optimized == cold
            optimized_plan = plan(
                Document(optimized.nodes, optimized.assets, optimized.document_key),
                target=sd.DISCORD_V2_DPY27,
            )
            cold_plan = plan(
                Document(cold.nodes, cold.assets, cold.document_key),
                target=sd.DISCORD_V2_DPY27,
            )
            assert optimized_plan.scene == cold_plan.scene
            assert optimized_plan.report == cold_plan.report
            assert optimized_plan.bindings.keys() == cold_plan.bindings.keys()
            assert optimized_plan.form_bindings.keys() == cold_plan.form_bindings.keys()
            assert optimized_plan.resources.keys() == cold_plan.resources.keys()
            runtime.commit(optimized_render)

    def test_one_changed_leaf_does_not_render_its_parent_or_sibling(self) -> None:
        class Counting(Component[ComponentsV2Target]):
            value: int = state(0)

            def __init__(self, label: str) -> None:
                self.label = label
                self.renders = 0

            @override
            def render(self) -> Text:
                self.renders += 1
                return Text(f"{self.label}:{self.value}")

        class Root(Component[ComponentsV2Target]):
            def __init__(self) -> None:
                self.left = Counting("left")
                self.right = Counting("right")
                self.renders = 0

            @override
            def render(self):
                self.renders += 1
                return (self.left.keyed("left"), self.right.keyed("right"))

        root = Root()
        runtime = ComponentRuntime(root)
        runtime.commit(runtime.prepare())

        root.left.value = 1
        changed = runtime.prepare(reuse_committed=True).tree

        assert root.renders == 1
        assert root.left.renders == 2
        assert root.right.renders == 1
        assert changed.nodes == (placed("left", Text("left:1")), placed("right", Text("right:0")))


class Nest(Component[ComponentsV2Target]):
    """A chain of child components with long boundary keys, exercising custom-ID shortening."""

    def __init__(self, depth: int) -> None:
        self.depth = depth
        self.child = Nest(depth - 1) if depth else None

    @override
    def render(self) -> sl.LayoutNode[ComponentsV2Target]:
        nodes: list[sl.LayoutNode[ComponentsV2Target]] = [Row((Button(label="x", on_click=self._click, key="click"),))]
        if self.child is not None:
            nodes.append(self.child.keyed(f"level{self.depth}" + "_padding" * 4))
        return sl.section(*nodes)

    async def _click(self, event: PressEvent) -> None: ...


def test_duplicate_sibling_embed_keys_are_rejected() -> None:
    class Duplicate(Component[ComponentsV2Target]):
        def __init__(self) -> None:
            self.one = Counter("one")
            self.two = Counter("two")

        @override
        def render(self):
            return [self.one.keyed("same"), self.two.keyed("same")]

    with pytest.raises(LayoutInvariantError, match="duplicate Boundary key"):
        commit_render(MessageRoot(Duplicate(), access=Everyone(), timeout=None))


class Tracked(Component[ComponentsV2Target]):
    def __init__(self, name: str, events: list[str]) -> None:
        self.name = name
        self.events = events

    @override
    def render(self) -> Text | Boundary[ComponentsV2Target]:
        return Text(self.name)

    @override
    def on_mount(self) -> None:
        self.events.append(f"mount:{self.name}")

    @override
    def on_unmount(self) -> None:
        self.events.append(f"unmount:{self.name}")


async def test_keyed_component_lifecycle_tracks_replacement_and_finish() -> None:
    events: list[str] = []

    class Parent(Tracked):
        def __init__(self) -> None:
            super().__init__("parent", events)
            self.child = Tracked("first", events)

        @override
        def render(self):
            return self.child.keyed("child")

    parent = Parent()
    message_root = MessageRoot(parent, access=Everyone(), timeout=None)
    commit_render(message_root)
    assert events == ["mount:parent", "mount:first"]

    parent.child = Tracked("second", events)
    message_root.invalidate()
    commit_render(message_root)
    assert events[-2:] == ["unmount:first", "mount:second"]

    await message_root.finish(disable=False)
    assert events[-2:] == ["unmount:second", "unmount:parent"]


def test_typed_context_flows_to_descendants_without_entering_component_state() -> None:
    greeting = ContextKey[str]("greeting")

    class Child(Component[ComponentsV2Target]):
        @override
        def render(self) -> Text:
            return Text(self.inject(greeting))

    class Parent(Component[ComponentsV2Target]):
        def __init__(self) -> None:
            self.child = Child()

        @override
        def render(self):
            self.provide(greeting, "hello from context")
            return self.child.keyed("child")

    view = commit_render(MessageRoot(Parent(), access=Everyone(), timeout=None))

    assert "hello from context" in payload_texts(view)
