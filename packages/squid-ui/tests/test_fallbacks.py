"""Error boundaries replace a failing subtree with a fallback instead of failing the render."""

import logging
from dataclasses import KW_ONLY
from typing import Any, cast, override

import pytest

import squid_ui as ui
from squid_ui import testing
from squid_ui.runtime import ComponentRuntime
from squid_ui.runtime.preparation import ComponentPreparation


class Flaky(ui.Component):
    label: str = "child"
    _: KW_ONLY
    starts_broken: bool = False
    broken: bool = ui.state(False)

    @override
    def setup(self) -> None:
        self.broken = self.starts_broken

    @override
    def render(self) -> ui.LayoutNode:
        if self.broken:
            message = f"{self.label} failed"
            raise ValueError(message)
        return ui.paragraph(self.label)


class Root(ui.Component):
    children: tuple[ui.Component, ...]

    @override
    def render(self) -> ui.LayoutNode:
        return ui.section(*(child.keyed(str(index)) for index, child in enumerate(self.children)))


def shown_error(boundary: ui.ErrorBoundary[Any, Any]) -> ui.LayoutNode:
    return ui.paragraph(f"fallback: {boundary.error}")


def texts(runtime: ComponentRuntime) -> list[str]:
    render = runtime.prepare(reuse_committed=True)
    runtime.commit(render)
    return testing.texts(render.tree.nodes)


def test_a_failing_child_renders_the_fallback_and_logs_the_error(caplog: pytest.LogCaptureFixture) -> None:
    boundary = ui.ErrorBoundary(Flaky(starts_broken=True), shown_error)
    runtime = ComponentRuntime(Root((boundary, Flaky("sibling"))))

    with caplog.at_level(logging.ERROR):
        assert texts(runtime) == ["fallback: child failed", "sibling"]

    assert isinstance(boundary.error, ValueError)
    assert [record.exc_info and record.exc_info[1] for record in caplog.records] == [boundary.error]


def test_a_child_failing_after_it_rendered_is_caught_on_the_incremental_path() -> None:
    child = Flaky()
    runtime = ComponentRuntime(Root((ui.ErrorBoundary(child, shown_error), Flaky("sibling"))))
    assert texts(runtime) == ["child", "sibling"]

    child.broken = True

    assert texts(runtime) == ["fallback: child failed", "sibling"]


def test_suspense_shows_its_fallback_for_an_unloaded_child_without_a_loading_frontend() -> None:
    class Unloaded(ui.Component):
        @override
        async def on_load(self) -> None:
            pass

        @override
        def render(self) -> ui.LayoutNode:
            raise AssertionError("rendered before its load")

    assert testing.texts(testing.render_tree(ui.Suspense(Unloaded(), ui.paragraph("loading")))) == ["loading"]


async def test_retry_places_the_child_again() -> None:
    child = Flaky(starts_broken=True)
    boundary = ui.ErrorBoundary(child, shown_error)
    runtime = ComponentRuntime(boundary)
    assert texts(runtime) == ["fallback: child failed"]

    child.broken = False
    await boundary.retry(cast(Any, None))

    assert texts(runtime) == ["child"]


def test_the_nearest_boundary_catches_and_its_fallback_errors_go_further_up() -> None:
    def broken_fallback(boundary: ui.ErrorBoundary[Any, Any]) -> ui.LayoutNode:
        raise RuntimeError("fallback failed")

    inner = ui.ErrorBoundary(Flaky(starts_broken=True), broken_fallback)
    outer = ui.ErrorBoundary(inner, shown_error)
    runtime = ComponentRuntime(outer)

    assert texts(runtime) == ["fallback: fallback failed"]
    assert isinstance(inner.error, ValueError)


def test_an_error_outside_every_boundary_still_fails_the_render() -> None:
    runtime = ComponentRuntime(Root((Flaky(starts_broken=True),)))

    with pytest.raises(ValueError, match="child failed"):
        runtime.prepare()


async def test_a_failed_load_below_a_boundary_switches_it_to_the_fallback() -> None:
    class Broken(Flaky):
        @override
        async def on_load(self) -> None:
            raise ValueError("load failed")

    child = Broken()
    boundary = ui.ErrorBoundary(child, shown_error)
    runtime = ComponentRuntime(boundary)
    discovery = runtime.prepare(defer=lambda component: component is child)
    assert discovery.tree.deferred == (child,)

    report = await ComponentPreparation().prepare(discovery.tree.deferred_paths)

    assert [entry.outcome for entry in report.components] == ["failed"]
    assert str(boundary.error) == "load failed"
    assert not child._loaded
    assert texts(runtime) == ["fallback: load failed"]


async def test_a_failed_load_outside_every_boundary_still_raises() -> None:
    class Broken(Flaky):
        @override
        async def on_load(self) -> None:
            raise ValueError("load failed")

    child = Broken()
    runtime = ComponentRuntime(Root((child,)))
    discovery = runtime.prepare(defer=lambda component: component is child)

    with pytest.raises(ValueError, match="load failed"):
        await ComponentPreparation().prepare(discovery.tree.deferred_paths)
