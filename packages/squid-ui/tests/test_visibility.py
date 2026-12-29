"""Visibility follows delivered fragments, independently of logical instance lifetime."""

from typing import override

import pytest

import squid_ui as ui
import squid_ui.ext.html as html
from squid_ui.paths import ROOT, ComponentPath
from squid_ui.planning import plan
from squid_ui.planning.composition import CertificateScope
from squid_ui.runtime import ComponentRuntime


class Editor(ui.Component):
    def __init__(self, events: list[str]) -> None:
        self.events = events

    @override
    def render(self) -> ui.LayoutNode:
        return ui.paragraph("x" * 40)

    @override
    def on_mount(self) -> None:
        self.events.append("mount")

    @override
    def on_show(self, placement: ComponentPath) -> None:
        self.events.append(f"show:{placement}")

    @override
    def on_hide(self, placement: ComponentPath) -> None:
        self.events.append(f"hide:{placement}")

    @override
    def on_unmount(self) -> None:
        self.events.append("unmount")


class Screen(ui.Component):
    included: bool = ui.state(True)

    def __init__(self, events: list[str]) -> None:
        self.editor = Editor(events)

    @override
    def render(self) -> ui.LayoutNode:
        if not self.included:
            return ui.paragraph("closed")
        return ui.stack(
            self.editor.keyed("left").unbreakable(),
            self.editor.keyed("right").unbreakable(),
        ).paged(key="body", chars=50)


def test_shared_instance_visibility_changes_on_a_page_turn_without_unmounting() -> None:
    events: list[str] = []
    screen = Screen(events)
    runtime = ComponentRuntime(screen)
    tree_render = runtime.prepare()
    tree = tree_render.tree
    first = plan(tree.nodes, target=html.target())
    assert first.visible_components == frozenset({ROOT.child("left")})
    assert first.visible_components is not None
    runtime.commit(tree_render, visible={ROOT, *first.visible_components})
    assert events == ["mount", "show:left"]
    assert set(runtime.components) == {ROOT, ROOT.child("left"), ROOT.child("right")}
    assert set(runtime.visible_components) == {ROOT, ROOT.child("left")}
    assert first.certificate is CertificateScope.FAMILY
    (region,) = first.report.regions
    second = first.for_page({region.identity: 1})
    assert second.visible_components == frozenset({ROOT.child("right")})
    assert second.visible_components is not None

    runtime.discard(runtime.prepare(reuse_committed=True))
    assert events == ["mount", "show:left"]
    runtime.commit(runtime.prepare(reuse_committed=True), visible={ROOT, *second.visible_components})
    assert events == ["mount", "show:left", "hide:left", "show:right"]
    runtime.commit(runtime.prepare(reuse_committed=True), visible={ROOT, *second.visible_components})
    assert events == ["mount", "show:left", "hide:left", "show:right"]

    screen.included = False
    runtime.commit(runtime.prepare(), visible={ROOT})
    assert events[-2:] == ["hide:right", "unmount"]
    runtime.finish()


def test_finish_hides_each_shared_placement_before_unmounting_once() -> None:
    events: list[str] = []
    runtime = ComponentRuntime(Screen(events))
    runtime.commit(runtime.prepare())
    assert events[0] == "mount"
    assert set(events[1:]) == {"show:left", "show:right"}
    runtime.finish()
    assert set(events[-3:-1]) == {"hide:left", "hide:right"}
    assert events[-1] == "unmount"
    assert not runtime.visible_components


def test_an_unknown_visible_placement_does_not_settle_the_candidate() -> None:
    runtime = ComponentRuntime(Screen([]))
    candidate = runtime.prepare()
    with pytest.raises(ui.errors.LayoutInvariantError, match="visible placements"):
        runtime.commit(candidate, visible={ROOT.child("not-declared")})
    assert not candidate.settled
    runtime.discard(candidate)
    runtime.finish()
