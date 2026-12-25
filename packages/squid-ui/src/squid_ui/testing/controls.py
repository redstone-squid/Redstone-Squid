"""Exercise semantic controls in a component render."""

from collections.abc import Mapping

from squid_ui._placements import PlacementScopes
from squid_ui.authoring.semantic import Action, Choices, FormTrigger, RoutedSelection
from squid_ui.interactions import ActionResponder, ChoiceEvent
from squid_ui.interactions.scope import InteractionScope
from squid_ui.runtime.definition import AnyComponent
from squid_ui.runtime.expansion import render_component_tree
from squid_ui.selectors import query, select
from squid_ui.testing.events import press_event, selection_event, submit_event
from squid_ui.testing.tree import Tree, find


def control(tree: Tree, key: str) -> Action:
    """The single control keyed `key` in `tree`."""
    return find(tree, Action, key=key)


def _render_control[T](component: AnyComponent, kind: type[T], key: str) -> tuple[T, InteractionScope]:
    """Resolve the same owner as a planned control without mounting the component."""
    tree = render_component_tree(component)
    match = query(tree.with_query_nodes(tree.nodes), select(kind).qualified_key(key)).one()
    assert match.owner is not None
    placements = PlacementScopes()
    placements.select(tree.components)
    return match.node, InteractionScope.at(match.owner, placements.selected)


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
    action, scope = _render_control(component, Action, key)
    await scope.invoke(action.on_trigger, press_event(actor=actor, responder=responder))


async def choose(
    component: AnyComponent,
    key: str,
    *values: str,
    actor: str = "1",
    responder: ActionResponder | None = None,
) -> None:
    """Directly invoke a picker's change handler with the selected keys, without dispatch."""
    picker, scope = _render_control(component, Choices, key)
    if isinstance(picker.selection, RoutedSelection):
        message = f"choices {key!r} submit to a route and have no callback"
        raise TypeError(message)
    event = selection_event(*values, actor=actor, responder=responder)
    await scope.invoke(picker.selection.on_change, ChoiceEvent.from_selection(event, picker.selection.value, values))


async def submit(
    component: AnyComponent,
    key: str,
    values: Mapping[str, object],
    *,
    actor: str = "1",
    responder: ActionResponder | None = None,
) -> None:
    """Directly call the keyed form trigger with supplied values; no parsing or validation runs."""
    trigger, scope = _render_control(component, FormTrigger, key)
    await scope.invoke(trigger.on_submit, submit_event(values, actor=actor, responder=responder))
