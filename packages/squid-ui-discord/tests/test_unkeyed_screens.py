"""Only rows, and controls that accept old presses, need keys."""

from functools import partial
from typing import override

import pytest

import squid_ui as ui
from squid_ui.errors import LayoutError
from squid_ui.ext.discord.testing import stage


class Rows(ui.Component):
    notice: bool = ui.state(False)
    rows: tuple[int, ...] = ui.state(tuple(range(9)))

    async def toggle(self, event: ui.PressEvent) -> None:
        self.notice = not self.notice

    async def remove(self, removed: int, event: ui.PressEvent) -> None:
        self.rows = tuple(row for row in self.rows if row != removed)

    @override
    def render(self) -> ui.LayoutNode:
        rows = (
            ui.stack(
                ui.paragraph(f"Row {row}"),
                ui.action_row(ui.action(f"Remove {row}", partial(self.remove, row))),
                key=str(row),
            ).unbreakable()
            for row in self.rows
        )
        return ui.section(
            ui.paragraph("Notice") if self.notice else None,
            ui.action_row(ui.action("Dismiss", self.toggle)) if self.notice else None,
            ui.paginated(*rows, title="Rows", page_size=3),
            ui.action_row(ui.action("Notify", self.toggle)),
            title="Screen",
        )


async def test_a_pager_keeps_its_page_when_content_appears_above_it_or_its_first_row_goes() -> None:
    async with stage(Rows()) as staged:
        await staged.press("Next")
        await staged.press("Notify")
        await staged.press("Remove 3")
        await staged.press("Remove 4")
        assert staged.component.rows == (0, 1, 2, 5, 6, 7, 8)


class OldPresses(ui.Component):
    async def go(self, event: ui.PressEvent) -> None: ...

    @override
    def render(self) -> ui.LayoutNode:
        return ui.action_row(ui.action("Go", self.go, mode=ui.NAVIGATION_MODE))


async def test_a_control_that_accepts_old_presses_needs_a_key() -> None:
    refusal = pytest.RaisesExc(LayoutError, match="'Go' accepts presses made before a redraw")
    with pytest.RaisesGroup(refusal, allow_unwrapped=True, flatten_subgroups=True):
        async with stage(OldPresses()):
            pass
