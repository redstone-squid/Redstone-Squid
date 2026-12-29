"""A toggle is one boolean identity with explicit state ownership."""

from collections.abc import Awaitable, Callable
from typing import override

import squid_ui as ui
from squid_ui.ext.discord import DISCORD_V2_DPY27
from squid_ui.ext.discord import scene as discord_scene
from squid_ui.ext.discord.target_types import ComponentsV2Target
from squid_ui.interactions import ActionMode, Actor, PressEvent, Visibility
from squid_ui.interactions.forms import FormLike, SubmitHandler
from squid_ui.palette import ActionStyle
from squid_ui.planning.result import PlanResult
from squid_ui.runtime.expansion import render_component_tree


async def _ignore(_event: object) -> None: ...


class _Responder:
    def __init__(self) -> None:
        self.acknowledged = False
        self.invalidated = False

    async def acknowledge(self) -> None:
        self.acknowledged = True

    async def notice(self, text: ui.TextLike, *, visibility: Visibility = Visibility.PRIVATE) -> None: ...

    async def redirect(self, url: str) -> None: ...

    def finish_on_success(self) -> None: ...

    def on_success[ValueT](
        self, callback: Callable[[], Awaitable[ValueT]], *, name: str | None = None
    ) -> ui.runtime.PostCommitOperation[ValueT]:
        raise AssertionError

    async def present_form(
        self,
        form: FormLike,
        *,
        key: str = "form",
        on_submit: SubmitHandler | None = None,
        mode: ActionMode | None = None,
        label: ui.TextLike = "",
        record=None,
    ) -> None: ...

    def invalidate(self) -> None:
        self.invalidated = True


def _event(responder: _Responder | None = None) -> PressEvent:
    return PressEvent(Actor("7"), responder or _Responder(), context=None)


def _button(result: PlanResult[discord_scene.ComponentsV2]) -> discord_scene.Button:
    row = next(
        node
        for node in result.scene.expect_body(discord_scene.ComponentsV2).children
        if isinstance(node, discord_scene.Row)
    )
    button = row.items[0]
    assert isinstance(button, discord_scene.Button)
    return button


def _recorder[EventT]() -> tuple[list[EventT], Callable[[EventT], Awaitable[None]]]:
    seen: list[EventT] = []

    async def record(event: EventT) -> None:
        seen.append(event)

    return seen, record


async def test_toggle_reports_the_flipped_value_and_keeps_showing_its_owner() -> None:
    seen: list[ui.ToggleEvent]
    seen, record = _recorder()
    node = ui.toggle("Notifications", key="notices", on=False, on_change=record)

    result = ui.planning.plan(node, target=DISCORD_V2_DPY27)
    await result.bindings["notices"].handler(_event())

    assert _button(result).label == "Notifications: Off"
    assert [event.value for event in seen] == [True]


def test_toggle_lowering_uses_one_toned_button_and_custom_labels() -> None:
    result = ui.planning.plan(
        ui.toggle(
            "Web",
            key="web",
            on=True,
            on_change=_ignore,
            on_label="Enabled",
            off_label="Disabled",
            tone=ui.Tone.DANGER,
            available=False,
        ),
        target=DISCORD_V2_DPY27,
    )

    button = _button(result)
    assert button.label == "Web: Enabled"
    assert button.style is ActionStyle.DANGER
    assert button.disabled


def test_toggle_key_is_prefixed_through_embed() -> None:
    class Child(ui.Component[ComponentsV2Target]):
        @override
        def render(self):
            return ui.toggle("Web", key="web", on_change=_ignore)

    class Parent(ui.Component[ComponentsV2Target]):
        @override
        def setup(self) -> None:
            self.child = Child()

        @override
        def render(self):
            return self.child.keyed("settings")

    tree = render_component_tree(Parent())
    placement = tree.nodes[0]
    assert isinstance(placement, ui.semantic.ComponentPlacement)

    assert isinstance(placement.children[0], ui.semantic.Toggle)
    assert placement.children[0].key == "web"
