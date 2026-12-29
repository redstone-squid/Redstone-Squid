"""Components that discord.py can neither build nor parse."""

from types import SimpleNamespace
from typing import Any, cast, override

import discord
import pytest
from discord.components import _component_factory
from discord.ui.view import ViewStore

import squid_ui as ui
import squid_ui.ext.discord as sd
from squid_ui import DocumentLike
from squid_ui.ext.discord import scene
from squid_ui.ext.discord.messages.root import MessageRoot
from squid_ui.ext.discord.routing import Router
from squid_ui.ext.discord.target import DISCORD_V2_DPY27
from squid_ui.ext.discord.target_types import ComponentsV2Target
from squid_ui.ext.discord.testing import InteractionHarness, commit_render, interaction_harness, static_view
from squid_ui.ext.discord.testing.payloads import assert_within_limits
from squid_ui.palette import ActionStyle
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


class _Menu(ui.Component[ComponentsV2Target]):
    @override
    def setup(self) -> None:
        self.pressed: list[str] = []

    async def _archive(self, event: ui.PressEvent) -> None:
        self.pressed.append("archive")

    @override
    def render(self) -> DocumentLike[ComponentsV2Target]:
        return sd.v2.section(
            "Build",
            accessory=sd.v2.overflow_menu(
                sd.v2.overflow_item(sd.v2.button("Archive", self._archive, key="archive"), description="Hide it"),
                sd.v2.link_button("Open", "https://e.test"),
                sd.v2.overflow_group(
                    sd.v2.button("Delete", _press, key="delete", style=ActionStyle.DANGER), label="Danger"
                ),
            ),
        )


async def test_mounted_overflow_menu_serializes_and_dispatches() -> None:
    menu = _Menu()
    root = MessageRoot(menu, access=sd.Everyone(), timeout=None)
    view = commit_render(root)

    assert_within_limits(view)
    # Section, text, menu, three items. Groups are not components.
    assert view.total_children_count == 6
    accessory = view.to_components()[0]["accessory"]
    assert accessory["type"] == 25
    loose, danger = accessory["groups"]
    assert "label" not in loose and danger["label"] == "Danger"
    assert [item["style"] for item in (*loose["components"], *danger["components"])] == [1, 3, 2]
    assert loose["components"][0]["description"] == "Hide it"

    store = ViewStore(None)  # type: ignore[arg-type]
    store.add_view(view, 99)
    item = store._views[99][26, loose["components"][0]["custom_id"]]
    await item.callback(interaction_harness().source)
    assert menu.pressed == ["archive"]


@pytest.mark.parametrize(
    "node",
    [
        sd.v2.collapsible(sd.v2.collapsible_item("Notes", "Text", expanded=True)),
        sd.v2.row(
            sd.v2.overflow_menu(
                sd.v2.overflow_item(sd.v2.routed_button("Edit", "edit:1"), description="Change it"),
                sd.v2.overflow_group(sd.v2.link_button("Open", "https://e.test"), label="More"),
            )
        ),
    ],
)
def test_scenes_round_trip(node) -> None:
    result = plan(ui.Document((node,)), target=DISCORD_V2_DPY27)

    assert scene.Codec.from_dict(scene.Codec.to_dict(result.scene)) == result.scene


@pytest.mark.parametrize(
    ("node", "reason"),
    [
        (sd.v2.collapsible(sd.v2.collapsible_item("Outer", sd.v2.panel("Nested"))), "cannot hold a panel"),
        (
            sd.v2.collapsible(
                sd.v2.collapsible_item("Outer", sd.v2.collapsible(sd.v2.collapsible_item("Inner", "Text")))
            ),
            "cannot hold a panel or collapsible",
        ),
        (sd.v2.overflow_menu(), "0 groups"),
        (sd.v2.overflow_menu(*(sd.v2.routed_button("Edit", f"edit:{n}") for n in range(9))), "9 items"),
    ],
)
def test_planning_rejects_what_discord_would(node, reason: str) -> None:
    with pytest.raises(CompositionInfeasibleError, match=reason):
        plan(ui.Document((node,)), target=DISCORD_V2_DPY27)


@pytest.mark.parametrize("place", ["menu", "collapsible", "after menu", "outside"])
async def test_routed_controls_reach_the_router_once(place: str) -> None:
    routed = sd.v2.routed_button("Edit", "edit:1")
    nodes = {
        "menu": (sd.v2.row(sd.v2.overflow_menu(routed)),),
        "collapsible": (sd.v2.collapsible(sd.v2.collapsible_item("More", sd.v2.row(routed))),),
        "after menu": (
            sd.v2.section("Text", accessory=sd.v2.overflow_menu(sd.v2.link_button("Open", "https://e.test"))),
            sd.v2.row(routed),
        ),
        "outside": (sd.v2.row(routed),),
    }[place]
    router = Router()
    edited: list[int] = []

    @router.route("edit:{build_id:int}")
    async def edit(_interaction: discord.Interaction, build_id: int) -> None:
        edited.append(build_id)

    client = discord.Client(intents=discord.Intents.none())
    router.register(client)
    interaction: Any = InteractionHarness(client=client)
    interaction.data = {"component_type": 26 if place == "menu" else 2, "custom_id": "edit:1"}
    payload = static_view(list(nodes)).to_components()
    interaction.message = SimpleNamespace(
        flags=discord.MessageFlags(components_v2=True),
        components=[component for raw in payload if (component := _component_factory(cast(Any, raw))) is not None],
    )

    await sd.runtime.DiscordUIRuntime.dispatch_unmatched_control(interaction.source)

    # discord.py dispatches the last one itself.
    assert edited == ([] if place == "outside" else [1])
