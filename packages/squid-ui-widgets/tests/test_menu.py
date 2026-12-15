"""Menu: drilling into entries, and the chrome the machine owns on the way back out."""

from typing import override

import pytest

import squid_ui as ui
import squid_ui_widgets as widgets
from squid_ui.ext.discord.target_types import ComponentsV2Target
from squid_ui_widgets import testing as wt


class Screen(ui.Component[ComponentsV2Target]):
    def __init__(self, name: str) -> None:
        self.name = name

    @override
    def render(self):
        return ui.paragraph(f"screen: {self.name}")


def _settings(*, show_close: bool = False) -> widgets.Menu[ComponentsV2Target]:
    # V2 throughout because one entry embeds `Screen`, which is a V2 component. Naming the
    # element type lets the portable entries solve to the same dialect instead of defaulting.
    entries: list[widgets.MenuEntry[ComponentsV2Target]] = [
        widgets.MenuEntry("appearance", "Appearance", ui.paragraph("appearance body")),
        widgets.MenuEntry(
            "Administration",
            Screen("administration"),
            entries=[widgets.MenuEntry("Audit", ui.paragraph("audit body"), key="audit")],
        ),
    ]
    return widgets.Menu("Settings", entries, key="settings", show_close=show_close)


async def test_navigation_only_offers_reachable_destinations() -> None:
    harness = wt.mounted(_settings())

    assert harness.texts() == ["Settings"]
    assert harness.labels() == ["Appearance", "Administration"]

    await harness.press("settings.open.administration")

    assert harness.state == widgets.MenuState(("administration",))
    assert "screen: administration" in harness.texts()
    assert harness.labels() == ["Audit", "Back"]


async def test_the_path_deepens_on_the_way_in_and_home_empties_it() -> None:
    harness = wt.mounted(_settings())

    await harness.press("settings.open.administration")
    await harness.press("settings.open.audit")

    assert harness.state == widgets.MenuState(("administration", "audit"))

    await harness.press("settings.home")

    assert harness.state == widgets.MenuState()


async def test_closing_finishes_the_shell() -> None:
    """Menu.build_component configures the driver to finish when Close is pressed."""
    harness = wt.driving(_settings(show_close=True).build_component())

    await harness.press("settings.close")

    assert harness.finished


def test_an_entry_derives_its_key_from_its_label_and_duplicates_are_refused() -> None:
    assert widgets.MenuEntry("Appearance", ui.paragraph("body")).key == "appearance"

    with pytest.raises(ValueError, match="keys must be unique"):
        widgets.Menu(
            "Settings",
            [widgets.MenuEntry("Same", ui.paragraph("one")), widgets.MenuEntry("Same", ui.paragraph("two"))],
        )
