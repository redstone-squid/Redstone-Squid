"""Lower choice menus shared by document content and pagination controls."""

from typing import Any

from squid_i18n import tree
from squid_ui.authoring import semantic as sem
from squid_ui.authoring.presentations import SemanticRef
from squid_ui.content.text import resolve_text
from squid_ui.interactions import ActionBinding
from squid_ui.planning import controls
from squid_ui.planning.composition import PlanningContext
from squid_ui.planning.control_bindings import choice_binding
from squid_ui.planning.realizations import ReferencedText, SelectRealization


def unavailable_choice(
    reference: SemanticRef, label: str, *, selected: bool, context: PlanningContext
) -> ReferencedText:
    """Explain a choice omitted from a menu without losing its selected state."""
    if selected:
        label += " · " + resolve_text(context.chrome.selected, context.localization).plain()
    label += " · " + resolve_text(context.chrome.unavailable, context.localization).plain()
    return ReferencedText(reference, (tree.literal(label),))


def choice_select(
    value: sem.Choices[Any] | sem.RoutedChoices,
    key: str,
    context: PlanningContext,
    *,
    navigation: bool = False,
    row_labels: tuple[str, ...] | None = None,
    reference: SemanticRef,
) -> tuple[SelectRealization, ActionBinding | None]:
    if isinstance(value, sem.RoutedChoices):
        selected = set(value.selected)
        destination = controls.Route(value.route_id)
        binding = None
    else:
        selected = set(value.selection.value)
        destination = controls.Action(key, value.selection.policy.mode)
        binding = choice_binding(key, value, guard_path=reference.keys if value.rows else None)

    options: list[controls.Option] = []
    summaries: list[ReferencedText] = []
    placeholder = (
        resolve_text(value.placeholder, context.localization).plain() if value.placeholder is not None else None
    )
    for index, choice in enumerate(value.choices):
        chosen = choice.key in selected
        if not choice.available and not chosen:
            continue
        label = (
            row_labels[index] if row_labels is not None else resolve_text(choice.label, context.localization).plain()
        )
        if not choice.available:
            # Rowed menus attach each unavailable choice to its neighbouring option.
            if row_labels is None:
                summaries.append(unavailable_choice(reference, label, selected=True, context=context))
            if placeholder is None and value.maximum == 1:
                placeholder = resolve_text(context.chrome.unavailable, context.localization).plain()
            continue
        description = (
            resolve_text(choice.description, context.localization).plain() if choice.description is not None else None
        )
        options.append(controls.Option(label, choice.key, description, default=chosen, emoji=choice.emoji))
    maximum = min(value.maximum, len(options)) if len(options) < len(value.choices) else value.maximum
    select = controls.Select(tuple(options), destination, placeholder, value.minimum, maximum, not value.available)
    return SelectRealization(select, navigation=navigation, summaries=tuple(summaries) or None), binding
