"""Message preparation resolves only the controls the reader can actually use."""

import pytest

from squid_ui import scene
from squid_ui.content.entity import EntityType
from squid_ui.errors import LayoutInvariantError
from squid_ui.ext.discord import DISCORD_V2_DPY27
from squid_ui.ext.discord import scene as discord_scene
from squid_ui.ext.discord.messages.candidates import _MessagePlan
from squid_ui.interactions import ActionBinding, ActionEvent
from squid_ui.planning.result import PlanReport, PlanResult


async def handle(event: ActionEvent) -> None:
    pass


@pytest.mark.parametrize(
    "body",
    [
        discord_scene.ComponentsV2(
            (
                discord_scene.Panel(
                    (
                        discord_scene.Row(
                            (discord_scene.Button("Save", "button"), discord_scene.RoutedButton("Open", "route"))
                        ),
                        discord_scene.Section(
                            (discord_scene.Text("Details"),), discord_scene.Button("Edit", "accessory")
                        ),
                        discord_scene.Select((discord_scene.Option("One", "1"),), "select"),
                        discord_scene.EntitySelect(EntityType.USER, "entity"),
                    )
                ),
            )
        ),
        discord_scene.ClassicMessage(
            rows=(
                discord_scene.ClassicRow(
                    (discord_scene.Button("Save", "button"), discord_scene.Button("Edit", "accessory"))
                ),
                discord_scene.ClassicRow((discord_scene.Select((discord_scene.Option("One", "1"),), "select"),)),
                discord_scene.ClassicRow((discord_scene.EntitySelect(EntityType.USER, "entity"),)),
                discord_scene.ClassicRow((discord_scene.RoutedButton("Open", "route"),)),
            )
        ),
    ],
)
def test_message_plan_keeps_visible_bindings(body: scene.Body) -> None:
    bindings = {key: ActionBinding(key, handle) for key in ("button", "accessory", "select", "entity", "hidden")}
    plan = PlanResult(scene.Scene(1, "discord", 1, body), bindings, PlanReport())

    message = _MessagePlan.from_plan(plan)

    assert message.plan is plan
    assert message.keys == {"button", "accessory", "select", "entity"}
    assert all(binding is bindings[key] for key, binding in message.bindings.items())


def test_message_plan_rejects_missing_visible_binding() -> None:
    body: scene.Body = discord_scene.ComponentsV2(
        (discord_scene.Section((discord_scene.Text("Details"),), discord_scene.Button("Edit", "missing")),)
    )
    plan = PlanResult(scene.Scene(1, "discord", 1, body), {}, PlanReport())

    with pytest.raises(LayoutInvariantError, match="scene action 'missing' has no binding"):
        _MessagePlan.from_plan(plan)


@pytest.mark.parametrize("classic", [False, True])
def test_native_message_comparison_skips_encoding(classic: bool, monkeypatch) -> None:
    def message(text: str):
        body = (
            discord_scene.ClassicMessage(content=text)
            if classic
            else discord_scene.ComponentsV2((discord_scene.Text(text),))
        )
        return _MessagePlan.from_plan(PlanResult(scene.Scene(1, "discord", 1, body), {}, PlanReport()))

    def unexpected_encode(*args):
        pytest.fail("native delivery comparison encoded the scene")

    monkeypatch.setattr(scene.Codec, "dumps", unexpected_encode)
    delivered = message("before")
    assert message("before").shows(delivered)
    assert not message("after").shows(delivered)


@pytest.mark.parametrize(("left", "right", "equal"), [(True, 1, False), ((1, 2), [1, 2], True)])
def test_extension_message_comparison_uses_wire_values(left, right, equal: bool) -> None:
    def message(value):
        node = discord_scene.Extension("widget", 1, {"value": value})
        body = discord_scene.ComponentsV2((discord_scene.Row((node,)),))
        return _MessagePlan.from_plan(PlanResult(scene.Scene(1, DISCORD_V2_DPY27.id, 1, body), {}, PlanReport()))

    assert message(left).shows(message(right)) is equal
