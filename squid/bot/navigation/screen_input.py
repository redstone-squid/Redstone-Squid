"""/add: give the screen you have open something from a search, such as a pattern for an editor.

Screens take part by implementing `sd.TakesCommandInput` for `ADD`.
"""

from typing import Any, override

import squid_ui as ui
import squid_ui.ext.discord as sd
from squid.bot.routes import AppRequest
from squid.bot.ui import text_node, tr
from squid.bot.utils.autocomplete import CHOICE_NAME_LIMIT
from squid_ui.ext.discord import ChoiceEvent, PressEvent, Request, ResponseSpec, Screen, SessionSpec
from squid_ui.ext.discord.target_types import ComponentsV2Target

ADD = sd.ScreenCommand(tr(t"command-add-name = add"), target=tr(t"command-add-target-name = to"))

_GONE = tr(t"add-target-gone = That screen closed. Run the command again.")


async def add_to_screen(request: AppRequest, value: str, target: str | None) -> ui.LayoutNode[Any, Any] | None:
    """Deliver `value` to its screen, or show matches for typed text. Returns a reply, if any."""
    interaction = request.interaction
    assert interaction is not None
    pick = ADD.picked(value)
    found = await ADD.target(interaction, pick[0] if pick is not None else target)
    if found is None:
        if target is not None or ADD.is_pick(value):
            return text_node(_GONE)
        return text_node(
            tr(t"add-no-target = Nothing open in this channel takes additions. Open a draft or build editor first.")
        )
    if pick is not None:
        return None if await found.deliver(request, pick[1]) else text_node(_GONE)
    if ADD.is_pick(value):
        return text_node(_GONE)
    matches = await found.input.suggest(interaction, value)
    if not matches:
        return text_node(tr(t"add-no-matches = Nothing matches {value}."))
    if len(matches) == 1:
        return None if await found.deliver(request, matches[0][1]) else text_node(_GONE)

    async def accept(event: sd.ScreenResultEvent[object]) -> None:
        await found.input.accept(event, event.value)

    await found.screen.present_child(request, _Matches(found.label, tuple(matches)), on_result=accept)
    return None


class _Matches(Screen[object]):
    """Choose one of several matches for typed text."""

    policy = ResponseSpec(audience="personal", timeout=120, session=SessionSpec("add-matches"))

    def __init__(self, target: str, matches: tuple[tuple[str, object], ...]) -> None:
        self.target = target
        self.matches = matches

    @override
    def render(self) -> tuple[ui.LayoutNode[ComponentsV2Target, Request], ...]:
        return (
            ui.heading(self.target),
            ui.choices(
                *(
                    ui.choice(label[:CHOICE_NAME_LIMIT], key=str(index))
                    for index, (label, _) in enumerate(self.matches)
                ),
                on_change=self._pick,
                key="match",
                placeholder=tr(t"add-pick = Select a match to add it"),
            ),
            ui.actions(
                ui.action(tr(t"add-cancel = Cancel"), self._cancel, key="cancel"), key="add-actions", overflow="menu"
            ),
        )

    async def _pick(self, event: ChoiceEvent) -> None:
        self.complete(event, self.matches[int(event.selected[0])][1])

    async def _cancel(self, event: PressEvent) -> None:
        self.cancel(event)
