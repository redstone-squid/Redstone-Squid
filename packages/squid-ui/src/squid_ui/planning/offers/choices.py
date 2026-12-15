"""Lower choice menus shared by document content and pagination controls."""

from typing import Any

from squid_ui.authoring import semantic as sem
from squid_ui.content.text import resolve_text
from squid_ui.interactions import ActionBinding
from squid_ui.planning import controls
from squid_ui.planning.composition import PlanningContext
from squid_ui.planning.control_bindings import choice_binding
from squid_ui.planning.realizations import SelectRealization


def choice_select(
    value: sem.Choices[Any] | sem.RoutedChoices,
    key: str,
    context: PlanningContext,
    *,
    navigation: bool = False,
    row_labels: tuple[str, ...] | None = None,
    guard_path: tuple[str, ...] | None = None,
) -> tuple[SelectRealization, ActionBinding | None]:
    if isinstance(value, sem.RoutedChoices):
        selected = set(value.selected)
        destination = controls.Route(value.route_id)
        binding = None
    else:
        selected = set(value.selection.value)
        destination = controls.Action(key, value.selection.policy.mode)
        binding = choice_binding(key, value, guard_path=guard_path)

    options = tuple(
        controls.Option(
            row_labels[index] if row_labels is not None else resolve_text(choice.label, context.localization).plain(),
            choice.key,
            resolve_text(choice.description, context.localization).plain() if choice.description is not None else None,
            default=choice.key in selected,
        )
        for index, choice in enumerate(value.choices)
        if choice.available
    )
    placeholder = (
        resolve_text(value.placeholder, context.localization).plain() if value.placeholder is not None else None
    )
    select = controls.Select(options, destination, placeholder, value.minimum, value.maximum, not value.available)
    return SelectRealization(select, navigation=navigation), binding
