"""One Back for a screen's drill-downs, remembered per tab."""

from typing import override

import squid_ui as ui
import squid_ui_widgets as widgets
from squid_ui.ext.discord.testing import stage


class _Screen(ui.Component):
    def __init__(self) -> None:
        self.navigation = widgets.Navigation()
        rows = widgets.Browser(("a", "b"), identity=str, label=str, detail=lambda item: f"Opened {item}", key="rows")
        self.tabs = widgets.Tabs(
            (widgets.Tab("list", "List", rows), widgets.Tab("other", "Other", "Elsewhere")), key="tabs"
        )

    @override
    def render(self) -> ui.DocumentLike:
        ui.provide(widgets.navigation.current, self.navigation)
        return (self.tabs, ui.actions(self.navigation.back_action("Back"), key="screen-actions", overflow="menu"))


async def test_each_tab_keeps_its_drill_down_behind_one_back() -> None:
    async with stage(_Screen()) as staged:
        await staged.select("rows.open", ["b"])
        assert staged.has_text("Opened b")
        assert staged.is_visible("back")
        assert not staged.is_visible("rows.back")

        await staged.press("tabs.other")
        assert not staged.is_visible("back")
        await staged.press("tabs.list")
        assert staged.has_text("Opened b")

        await staged.press("back")
        assert not staged.has_text("Opened b")
        assert not staged.is_visible("back")
