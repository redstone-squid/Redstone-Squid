"""Materialized control windows use region limits and runtime-owned selection."""

from typing import override

import pytest

import squid_ui as ui
import squid_ui.ext.html as html
from squid_ui.pages import InitialPage
from squid_ui.planning import plan
from squid_ui.runtime import ComponentRuntime, PresentationState


async def _ignore(_event: object) -> None: ...


def test_region_can_page_atomic_control_windows() -> None:
    windows = ui.ref()
    document = ui.paginated(
        *(
            ui.choices(ui.choice(f"Choice {i}", key=str(i)), key=f"window-{i}", on_change=_ignore).unbreakable()
            for i in range(3)
        ),
        key="windows",
        title="",
        page_size=1,
        ref=windows,
    )
    result = plan(document, target=html.target(), inspect_layout=True)
    assert result.layout is not None
    region = result.layout.plan[windows].region
    assert region.page_count == ui.Known(3)
    assert "Choice 0" in html.Renderer().draw(result.scene)
    assert "Choice 2" not in html.Renderer().draw(result.scene)
    later = result.for_page({region.identity: 2})
    assert "Choice 2" in html.Renderer().draw(later.scene)
    assert "Choice 0" not in html.Renderer().draw(later.scene)


def test_region_window_size_is_positive() -> None:
    with pytest.raises(ValueError, match="page_size must be positive"):
        ui.paginated(key="windows", title="", page_size=0)


@pytest.mark.parametrize("inner", [True, False])
async def test_initial_anchor_uses_namespaced_content_and_is_consumed_after_delivery(
    inner: bool,
) -> None:
    class Rows(ui.Component):
        start = ui.ref()
        pager = ui.ref()

        @override
        def render(self) -> ui.LayoutNode:
            async def pressed(event: ui.PressEvent) -> None:
                await event.acknowledge()

            return ui.paginated(
                *(
                    ui.actions(
                        ui.action(str(i), pressed, key=f"row-{i}", ref=self.start if inner and i == 2 else None),
                        key=f"actions-{i}",
                        overflow="menu",
                        ref=self.start if not inner and i == 2 else None,
                    ).unbreakable()
                    for i in range(3)
                ),
                key="rows",
                title="",
                page_size=1,
                page=InitialPage(anchor=self.start),
                ref=self.pager,
            )

    class Screen(ui.Component):
        @override
        def setup(self) -> None:
            self.rows = Rows()

        @override
        def render(self) -> ui.LayoutNode:
            return self.rows.keyed("nested")

    screen = Screen()
    runtime = ComponentRuntime(screen)
    session = PresentationState()
    document = runtime.prepare().tree.nodes
    first = plan(document, target=html.target(), session=session, inspect_layout=True)
    assert first.scene.pagers[0].page == 2
    assert not session.cursors
    session.apply_updates(first.session_updates)
    assert first.layout is not None
    region = first.layout.plan[screen.rows.pager].region
    previous = first.for_page({region.identity: 0})
    session.apply_updates(previous.session_updates)
    assert plan(document, target=html.target(), session=session).scene.pagers[0].page == 0
    runtime.finish()
