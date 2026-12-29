"""Exercise semantic controls in a component render."""

from collections.abc import Mapping

from squid_i18n.text import source_text
from squid_ui._placements import PlacementScopes
from squid_ui.authoring.semantic import Action, Choices, FormTrigger, RoutedSelection
from squid_ui.interactions import ActionResponder, ChoiceEvent
from squid_ui.interactions.scope import InteractionScope
from squid_ui.paths import Key
from squid_ui.runtime.definition import AnyComponent
from squid_ui.runtime.expansion import render_component_tree
from squid_ui.selectors import query, select
from squid_ui.testing.events import press_event, selection_event, submit_event
from squid_ui.testing.tree import Tree, find


def control(tree: Tree, key: str) -> Action:
    """The single control keyed `key` in `tree`."""
    return find(tree, Action, key=key)


def _caption(node: object) -> str | None:
    label = getattr(node, "label", None) or getattr(node, "placeholder", None)
    return None if label is None else source_text(label)


def _render_control[T](component: AnyComponent, kind: type[T], name: str) -> tuple[T, InteractionScope]:
    """Resolve the same owner as a planned control without mounting the component.

    `name` is the control's caption or, when nothing has that caption, its key.
    """
    tree = render_component_tree(component)
    drawn = query(tree.with_query_nodes(tree.nodes), select(kind)).all()
    found = [match for match in drawn if _caption(match.node) == name] or [
        match for match in drawn if match.key == name
    ]
    assert len(found) == 1, f"{len(found)} controls are called {name!r}; drawn: {[_caption(m.node) for m in drawn]}"
    match = found[0]
    assert match.owner is not None
    placements = PlacementScopes()
    placements.select(tree.components)
    return match.node, InteractionScope.at(match.owner, placements.selected)


async def press(
    component: AnyComponent,
    name: str,
    *,
    actor: str = "1",
    responder: ActionResponder | None = None,
) -> None:
    """Render the component and directly invoke the handler of the Action called `name`.

    This bypasses mounted admission, guards, concurrency modes, and transactions.
    """
    action, scope = _render_control(component, Action, name)
    await scope.invoke(action.on_trigger, press_event(actor=actor, responder=responder))


async def choose(
    component: AnyComponent,
    name: str,
    *values: Key,
    actor: str = "1",
    responder: ActionResponder | None = None,
) -> None:
    """Directly invoke the change handler of the picker called `name` with the selected keys, without dispatch."""
    picker, scope = _render_control(component, Choices, name)
    if isinstance(picker.selection, RoutedSelection):
        message = f"choices {name!r} submit to a route and have no callback"
        raise TypeError(message)
    event = selection_event(*map(str, values), actor=actor, responder=responder)
    await scope.invoke(
        picker.selection.on_change, ChoiceEvent[object, Key].from_selection(event, picker.selection.value, values)
    )


async def submit(
    component: AnyComponent,
    name: str,
    values: Mapping[str, object],
    *,
    actor: str = "1",
    responder: ActionResponder | None = None,
) -> None:
    """Directly call the form trigger called `name` with supplied values; no parsing or validation runs."""
    trigger, scope = _render_control(component, FormTrigger, name)
    await scope.invoke(trigger.on_submit, submit_event(values, actor=actor, responder=responder))
