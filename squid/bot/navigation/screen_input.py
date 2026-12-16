"""Commands that act on the screen you have open, with a value found through autocomplete.

/add gives an editor a pattern or credit, and /compare gives build records another build.
Screens take part by implementing `sd.TakesCommandInput` for `ADD` or `COMPARE`.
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
COMPARE = sd.ScreenCommand(tr(t"command-compare-name = compare"), target=tr(t"command-compare-target-name = in"))

_GONE = tr(t"screen-command-gone = That screen closed. Run the command again.")


async def deliver(
    command: sd.ScreenCommand, request: AppRequest, value: str, target: str | None, *, nothing_open: ui.TextLike
) -> ui.LayoutNode[Any, Any] | None:
    """Deliver `value` to its screen, or show matches for typed text. Returns a reply, if any.

    `nothing_open` explains what to open when no screen in the channel takes `command`.
    """
    interaction = request.interaction
    assert interaction is not None
    pick = command.picked(value)
    found = await command.target(interaction, pick[0] if pick is not None else target)
    if found is None:
        return text_node(_GONE if target is not None or command.is_pick(value) else nothing_open)
    if pick is not None:
        return None if await found.deliver(request, pick[1]) else text_node(_GONE)
    if command.is_pick(value):
        return text_node(_GONE)
    matches = await found.input.suggest(interaction, value)
    if not matches:
        return text_node(tr(t"screen-command-no-matches = Nothing matches {value}."))
    if len(matches) == 1:
        return None if await found.deliver(request, matches[0][1]) else text_node(_GONE)

    async def accept(event: sd.ScreenResultEvent[object]) -> None:
        await found.input.accept(event, event.value)

    await found.screen.present_child(request, _Matches(found.label, tuple(matches)), on_result=accept)
    return None


class _Matches(Screen[object]):
    """Choose one of several matches for typed text."""

    policy = ResponseSpec(audience="personal", timeout=120, session=SessionSpec("command-matches"))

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
                placeholder=tr(t"screen-command-pick = Select a match"),
            ),
            ui.actions(
                ui.action(tr(t"screen-command-cancel = Cancel"), self._cancel, key="cancel"),
                key="match-actions",
                overflow="menu",
            ),
        )

    async def _pick(self, event: ChoiceEvent) -> None:
        self.complete(event, self.matches[int(event.selected[0])][1])

    async def _cancel(self, event: PressEvent) -> None:
        self.cancel(event)
