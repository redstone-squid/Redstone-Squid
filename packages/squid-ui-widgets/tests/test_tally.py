"""Host-owned tally rendering and dispatch."""

from typing import cast

import pytest

import squid_ui as ui
import squid_ui.ext.discord
import squid_ui_widgets as widgets
from squid_ui.ext.discord import scene as discord_scene
from squid_ui.selectors import query, select

OPTIONS = (
    widgets.TallyOption("yes", "Yes", 3, mine=True, emoji="✅"),
    widgets.TallyOption("no", "No", 1),
)


def test_inert_tally_renders_counts_bars_and_reader_selection() -> None:
    result = ui.planning.plan(widgets.tally(OPTIONS, key="vote"), target=squid_ui.ext.discord.DISCORD_V2_DPY27)
    text = [match.node.content for match in query(result.scene, select(discord_scene.Text)).all()]

    assert any(value.startswith("Yes:") and value.endswith("75%") for value in text)
    assert any(value.startswith("No:") and value.endswith("25%") for value in text)
    assert any("✅ Yes — 3 · Selected" in value for value in text)
    assert any("No — 1" in value for value in text)


async def test_mounted_tally_dispatches_the_selected_value() -> None:
    seen: list[ui.ChoiceEvent] = []

    async def vote(event: ui.ChoiceEvent) -> None:
        seen.append(event)

    result = ui.planning.plan(
        widgets.tally(OPTIONS, key="vote", on_vote=vote), target=squid_ui.ext.discord.DISCORD_V2_DPY27
    )
    picker = query(result.scene, select(discord_scene.Select)).all()[0].node
    await result.bindings[picker.action].handler(
        ui.SelectionEvent(
            ui.interactions.Actor("7"),
            cast(ui.interactions.ActionResponder, object()),
            context=None,
            values=("yes",),
        )
    )

    assert seen[0].selected == ("yes",)


def test_mounted_tally_inherits_select_adaptation_for_many_options() -> None:
    async def vote(_event: ui.ChoiceEvent) -> None: ...

    options = tuple(widgets.TallyOption(str(index), f"Option {index}", index) for index in range(6))
    result = ui.planning.plan(
        widgets.tally(options, key="vote", on_vote=vote), target=squid_ui.ext.discord.DISCORD_V2_DPY27
    )

    assert query(result.scene, "scene.Select").exists()


def test_routed_tally_uses_one_restart_surviving_selection_route() -> None:
    result = ui.planning.plan(
        widgets.tally(OPTIONS, key="vote", route_id="poll:vote"),
        target=squid_ui.ext.discord.DISCORD_V2_DPY27,
    )
    picker = query(result.scene, select(discord_scene.RoutedSelect)).all()[0].node

    assert picker.route_id == "poll:vote"
    assert [option.value for option in picker.options] == ["yes", "no"]


def test_tally_rejects_invalid_inputs() -> None:
    async def vote(_event: ui.ChoiceEvent) -> None: ...

    with pytest.raises(ValueError, match="at least one option"):
        widgets.tally((), key="vote")
    with pytest.raises(ValueError, match="on_vote or route_id"):
        widgets.tally(OPTIONS, key="vote", on_vote=vote, route_id="poll:vote")
    with pytest.raises(ValueError, match="at least every option count"):
        widgets.tally(OPTIONS, key="vote", total=2)


def test_tally_uses_host_wording() -> None:
    chrome = ui.chrome.Chrome(tally_option=lambda label, count: ui.text.md(t"{label}: {count} votes"))
    result = ui.planning.plan(
        widgets.tally(OPTIONS, key="vote", chrome=chrome), target=squid_ui.ext.discord.DISCORD_V2_DPY27
    )
    text = [match.node.content for match in query(result.scene, select(discord_scene.Text)).all()]
    assert any("✅ Yes: 3 votes · Selected" in value for value in text)
