"""Mounted selection limits follow the options on the displayed page."""

from typing import override

import squid_ui as sl
import squid_ui.ext.discord as sd
from squid_ui.ext.discord.target_types import ComponentsV2Target
from squid_ui.ext.discord.testing import stage


class Picker(sl.Component[ComponentsV2Target, sd.Request]):
    selected: tuple[str, ...] = sl.state(("a", "b"))

    @override
    def render(self) -> sl.LayoutNode[ComponentsV2Target, sd.Request]:
        rows = sl.bullets(*(sl.bullet(f"Row {key}", key=key) for key in "abcd"), key="rows", group_size=2)
        return sl.choices(
            *(sl.choice(key, key=key) for key in "abcd"),
            key="pick",
            selection=self.selected,
            on_change=self.change,
            minimum=1,
            maximum=2,
        ).windowed(rows, initial=self.selected[0])

    async def change(self, event: sd.ChoiceEvent) -> None:
        self.selected = event.selected


async def test_page_capacity_tracks_off_page_picks_and_tallies_stay_in_sync() -> None:
    picker = Picker()
    async with stage(picker) as ui:
        assert ui.control("pick").payload["min_values"] == 1
        await ui.press(selector='Button[label="Next"]')
        assert ui.is_visible("pick")
        assert not ui.is_enabled("pick")
        assert ui.has_text("Row c")
        assert not ui.has_text("Row b")
        assert picker.selected == ("a", "b")
        await ui.press(selector='Button[label="Previous"]')
        await ui.select("pick", ["a"])
        await ui.press(selector='Button[label="Next"]')
        menu = ui.control("pick").payload
        assert not menu["disabled"]
        assert (menu["min_values"], menu["max_values"]) == (0, 1)
        await ui.select("pick", ["c"])
        assert picker.selected == ("a", "c")
        await ui.select("pick", [])
        assert picker.selected == ("a",)
        ui.assert_within_limits()


async def test_initial_selection_opens_the_matching_group_once() -> None:
    picker = Picker()
    picker.selected = ("d",)
    async with stage(picker) as ui:
        assert ui.has_text("Row d")
        await ui.press(selector='Button[label="Previous"]')
        assert ui.has_text("Row a")
        assert picker.selected == ("d",)
