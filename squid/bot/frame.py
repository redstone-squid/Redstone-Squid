"""The layout shared by bot screens, and the confirmation that can interrupt it.

See [the screen guide](../../docs/bot-screens.md#screen-frame).
"""

from collections.abc import Awaitable, Callable, Collection, Sequence
from dataclasses import KW_ONLY
from typing import Any, override

import squid_ui as ui
import squid_ui_widgets as widgets
from squid.bot.chrome import CHROME
from squid.bot.edit_controller import EditController
from squid.bot.utils.permissions import Grants
from squid.core.permissions.domain import PermissionNode
from squid_ui.ext.discord import Request
from squid_ui.ext.discord.target_types import ComponentsV2Target

type _Node = ui.LayoutNode[ComponentsV2Target, Request]
type _Control[ContextT] = ui.semantic.Action[ContextT] | ui.semantic.FormTrigger[ContextT] | ui.semantic.Link
type _Content[ContextT] = (
    ui.LayoutNode[ComponentsV2Target, ContextT] | Sequence[ui.Conditional[ui.LayoutNode[ComponentsV2Target, ContextT]]]
)


class ScreenFrame[ContextT: Request = Request](ui.StatelessComponent[ComponentsV2Target, ContextT]):
    """Lay out a screen: heading and intro, body, edit controls, a note, then the screen's actions.

    `body` and `actions` skip `None` and `False` entries, so `condition and node` works.
    A separator, dropped first when space runs out, sets the body apart from what follows it.
    The body is usually `widgets.Tabs`, whose tabs may hold their own tabs or a `widgets.Browser`.
    While `body` is `None` the frame shows a loading status under the heading. A pending
    `interrupt`, usually a `Confirmation`, replaces the whole frame until it is answered.

    `edits` adds Refresh when reloading after a save failed. Editors that stage changes also
    pass `undo=True` for Undo and Redo. Settings that save on each change leave it off.

    A screen that provides `widgets.navigation.current` gets one Back, for the innermost
    visible step, last in the final row. A `Browser` anywhere in the body records its
    open items there instead of drawing its own Back.
    """

    _: KW_ONLY
    body: (
        ui.LayoutNode[ComponentsV2Target, ContextT]
        | Sequence[ui.Conditional[ui.LayoutNode[ComponentsV2Target, ContextT]]]
        | None
    )
    title: ui.TextLike | None = None
    intro: ui.TextLike | None = None
    interrupt: ui.LayoutNode[ComponentsV2Target, ContextT] | None = None
    edits: EditController | None = None
    undo: bool = False
    note: ui.TextLike | None = None
    actions: Sequence[ui.Conditional[_Control[ContextT]]] = ()

    @override
    def render(self) -> ui.DocumentLike[ComponentsV2Target, ContextT]:
        if self.interrupt is not None:
            return (self.interrupt,)
        header = (
            self.title is not None and ui.heading(self.title).keep_with_next(),
            self.intro is not None and ui.paragraph(self.intro),
        )
        if self.body is None:
            return (*header, ui.status(CHROME.loading))
        edits: tuple[_Node, ...] = ()
        if self.edits is not None:
            edits = self.edits.controls() if self.undo else self.edits.refresh_controls()
        navigation = ui.use(widgets.navigation.current, default=None)
        back = None if navigation is None else navigation.back_action(CHROME.back)
        actions = (*filter(None, self.actions), back)
        body = tuple(node for node in self.body if node) if isinstance(self.body, Sequence) else (self.body,)
        footer = (
            *edits,
            self.note is not None and ui.note(self.note),
            any(actions) and ui.actions(*actions, overflow="menu"),
        )
        # A line or two of text needs no separator.
        divided = any(footer) and not all(isinstance(node, ui.semantic.Paragraph | ui.semantic.Status) for node in body)
        return (*header, *body, divided and ui.divider().optional(), *footer)


class Confirmation(ui.Reactive):
    """Hold at most one question that must be confirmed before a change is made.

    Pass `pending` to `ScreenFrame(interrupt=...)`. Confirming rechecks `requires` against
    `grants`, then runs the callback. Cancel, or a press on a question that a newer one
    replaced, changes nothing.
    """

    pending: widgets.ComponentDriver[widgets.DecisionState, ComponentsV2Target, Any] | None = ui.state(
        None, opaque=True
    )

    def __init__(self, grants: Grants | None = None) -> None:
        self._grants = grants

    def ask(
        self,
        title: ui.TextLike,
        prompt: ui.TextLike | _Content[Any],
        *,
        confirm: ui.TextLike,
        cancel: ui.TextLike | None = None,
        on_confirm: Callable[[ui.ActionEvent[Any]], Awaitable[None]],
        note: ui.TextLike | None = None,
        requires: Collection[PermissionNode] = (),
        denied: ui.TextLike | None = None,
        tone: ui.Tone = ui.Tone.DANGER,
        key: str = "confirm",
    ) -> None:
        """Replace any open question with this one.

        Args:
            title: What is being confirmed, such as "Delete starboard".
            prompt: The question and any details the reader needs to decide.
            confirm: The confirm button's label, naming the change.
            cancel: Replaces "Cancel" on the other button, for when the change is itself a cancellation.
            on_confirm: Makes the change. It receives the press, for notices.
            note: A consequence shown just above the buttons, such as "This cannot be undone."
            requires: The viewer must still hold one of these when confirming.
            denied: Replaces the generic refusal when `requires` fails.
        """

        async def confirmed(event: widgets.TransitionEvent[widgets.DecisionState, Any]) -> None:
            if self.pending is not question:
                await event.source.acknowledge()
                return
            self.pending = None
            if requires:
                assert self._grants is not None, "a question that requires permissions needs grants"
                if not await self._grants.confirm(event.source, *requires, denied=denied):
                    return
            await on_confirm(event.source)

        async def cancelled(event: widgets.TransitionEvent[widgets.DecisionState, Any]) -> None:
            if self.pending is question:
                self.pending = None

        question = widgets.confirm(
            prompt,
            key=key,
            on_confirm=confirmed,
            on_cancel=cancelled,
            confirm_label=confirm,
            cancel_label=cancel,
            tone=tone,
            layout=lambda controls: (
                ui.section(*controls.prompt, title=ui.heading(title)),
                note is not None and ui.note(note),
                ui.action_row(controls.choose("confirm"), controls.choose("cancel")),
            ),
        )
        self.pending = question
