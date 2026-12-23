"""Collapsibles and thumbnail sizes, which discord.py cannot build itself."""

from typing import override

import pytest

import squid_ui as ui
import squid_ui.ext.discord as sd
from squid_ui import DocumentLike
from squid_ui.ext.discord import scene
from squid_ui.ext.discord.messages.root import MessageRoot
from squid_ui.ext.discord.target import DISCORD_V2_DPY27
from squid_ui.ext.discord.target_types import ComponentsV2Target
from squid_ui.ext.discord.testing import commit_render
from squid_ui.ext.discord.testing.payloads import assert_within_limits
from squid_ui.planning import plan
from squid_ui.planning.errors import CompositionInfeasibleError


async def _press(event: ui.PressEvent) -> None: ...


class _Screen(ui.Component[ComponentsV2Target]):
    @override
    def render(self) -> DocumentLike[ComponentsV2Target]:
        return sd.v2.panel(
            sd.v2.collapsible(
                sd.v2.collapsible_item(
                    "Details",
                    sd.v2.section(
                        "Body", accessory=sd.v2.thumbnail("https://e.test/a.png", size=sd.v2.ThumbnailSize.SMALL)
                    ),
                    sd.v2.row(sd.v2.button("Open", _press, key="open")),
                    description="More",
                    expanded=True,
                ),
                sd.v2.collapsible_item("Notes", "Text"),
            )
        )


def test_mounted_collapsible_serializes_and_registers_nested_controls() -> None:
    root = MessageRoot(_Screen(), access=sd.Everyone(), timeout=None)
    view = commit_render(root)

    assert_within_limits(view)
    # Panel, collapsible, section, text, thumbnail, row, button, text. Items are not components.
    assert view.total_children_count == 8
    assert any(item.is_dispatchable() for item in view.walk_children())
    payload = view.to_components()[0]["components"][0]
    assert payload["type"] == 24
    first, second = payload["items"]
    assert (first["label"], first["description"], first["expanded"]) == ("Details", "More", True)
    assert first["components"][0]["accessory"]["size"] == 4
    assert (second["expanded"], second["components"][0]["content"]) == (False, "Text")


def test_collapsible_scene_round_trips() -> None:
    document = ui.Document((sd.v2.collapsible(sd.v2.collapsible_item("Notes", "Text", expanded=True)),))
    result = plan(document, target=DISCORD_V2_DPY27)

    assert scene.Codec.from_dict(scene.Codec.to_dict(result.scene)) == result.scene


@pytest.mark.parametrize(
    ("child", "reason"),
    [
        (sd.v2.row(sd.v2.routed_button("Open", "route:1")), "routed controls"),
        (sd.v2.panel("Nested"), "cannot hold a panel"),
        (sd.v2.collapsible(sd.v2.collapsible_item("Inner", "Text")), "cannot hold a panel or collapsible"),
    ],
)
def test_collapsible_rejects_contents_that_would_not_work(child, reason: str) -> None:
    with pytest.raises(CompositionInfeasibleError, match=reason):
        plan(
            ui.Document((sd.v2.collapsible(sd.v2.collapsible_item("Outer", child)),)),
            target=DISCORD_V2_DPY27,
        )
