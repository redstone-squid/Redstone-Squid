"""Exercise semantic controls in a component render."""

from collections.abc import Mapping

from squid_ui.authoring.semantic import Action, Choices, FormTrigger
from squid_ui.interactions import ActionResponder, ChoiceEvent
from squid_ui.runtime.definition import AnyComponent
from squid_ui.testing.events import press_event, selection_event, submit_event
from squid_ui.testing.tree import Tree, find, render_tree


def control(tree: Tree, key: str) -> Action:
    """The single control keyed `key` in `tree`."""
    return find(tree, Action, key=key)


async def press(
    component: AnyComponent,
    key: str,
    *,
    actor: str = "1",
    responder: ActionResponder | None = None,
) -> None:
    """Render the component and directly invoke the keyed Action handler.

    This bypasses mounted admission, guards, concurrency modes, and transactions.
    """
    await control(render_tree(component), key).on_trigger(press_event(actor=actor, responder=responder))


async def choose(
    component: AnyComponent,
    key: str,
    *values: str,
    actor: str = "1",
    responder: ActionResponder | None = None,
) -> None:
    """Directly invoke a picker's change handler with the selected keys, without dispatch."""
    picker = find(render_tree(component), Choices, key=key)
    event = selection_event(*values, actor=actor, responder=responder)
    await picker.selection.on_change(ChoiceEvent.from_selection(event, picker.selection.value, values))


async def submit(
    component: AnyComponent,
    key: str,
    values: Mapping[str, object],
    *,
    actor: str = "1",
    responder: ActionResponder | None = None,
) -> None:
    """Directly call the keyed form trigger with supplied values; no parsing or validation runs."""
    trigger = find(render_tree(component), FormTrigger, key=key)
    await trigger.on_submit(submit_event(values, actor=actor, responder=responder))
