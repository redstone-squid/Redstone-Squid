"""Lower choice menus shared by document content and pagination controls."""

from typing import Any

from squid_i18n import tree
from squid_ui.authoring import semantic as sem
from squid_ui.authoring.presentations import SemanticRef
from squid_ui.chrome import Chrome
from squid_ui.content.text import Localization, Text
from squid_ui.interactions import ActionBinding
from squid_ui.planning import controls
from squid_ui.planning.composition import PlanningContext
from squid_ui.planning.control_bindings import choice_binding
from squid_ui.planning.realizations import ReferencedText, SelectRealization, TextSequenceRealization


def unavailable_choice(
    reference: SemanticRef, label: str, *, selected: bool, context: PlanningContext
) -> ReferencedText:
    """Explain a choice omitted from a menu without losing its selected state."""
    if selected:
        label += " · " + Text(context.chrome.selected).document(context.localization).plain()
    label += " · " + Text(context.chrome.unavailable).document(context.localization).plain()
    return ReferencedText(reference, (tree.literal(label),))


def option_rows(
    options: tuple[controls.Option, ...], reference: SemanticRef, chrome: Chrome, localization: Localization
) -> tuple[ReferencedText, ...]:
    """Write a menu's options as text, for when none of them can be picked."""
    rows: list[ReferencedText] = []
    for option in options:
        label = option.label
        if option.description:
            label += f" — {option.description}"
        if option.default:
            label += " · " + Text(chrome.selected).document(localization).plain()
        rows.append(ReferencedText(reference, (tree.literal(label),)))
    return tuple(rows)


def readonly_menu(
    menu: SelectRealization, reference: SemanticRef, context: PlanningContext
) -> TextSequenceRealization | None:
    """Show a menu as text when too few of its options are available to submit it, or return None."""
    options, minimum = menu.node.options, menu.node.min_values
    if options and len(options) >= minimum:
        return None
    summaries = menu.summaries or ()
    if options:
        reason = context.chrome.multi_choice_too_few(minimum)
    elif not summaries:
        reason = context.chrome.multi_choice_empty
    else:
        return TextSequenceRealization(summaries)
    return TextSequenceRealization(
        (*summaries, *option_rows(options, reference, context.chrome, context.localization)),
        notice=Text(reason).document(context.localization).nodes,
    )


def choice_select(
    value: sem.Choices[Any],
    key: str,
    context: PlanningContext,
    *,
    navigation: bool = False,
    row_labels: tuple[str, ...] | None = None,
    reference: SemanticRef,
) -> tuple[SelectRealization, ActionBinding | None]:
    selected = set(value.selection.value)
    if isinstance(value.selection, sem.RoutedSelection):
        destination = value.selection.route
        binding = None
    else:
        destination = controls.Action(key, value.selection.policy.mode)
        binding = choice_binding(key, value, value.selection, guard_path=reference.keys if value.rows else None)

    options: list[controls.Option] = []
    summaries: list[ReferencedText] = []
    placeholder = (
        Text(value.placeholder).document(context.localization).plain() if value.placeholder is not None else None
    )
    for index, choice in enumerate(value.choices):
        chosen = choice.key in selected
        if not choice.available and not chosen:
            continue
        label = (
            row_labels[index] if row_labels is not None else Text(choice.label).document(context.localization).plain()
        )
        if not choice.available:
            # Rowed menus attach each unavailable choice to its neighbouring option.
            if row_labels is None:
                summaries.append(unavailable_choice(reference, label, selected=True, context=context))
            if placeholder is None and value.maximum == 1:
                placeholder = Text(context.chrome.unavailable).document(context.localization).plain()
            continue
        description = (
            Text(choice.description).document(context.localization).plain() if choice.description is not None else None
        )
        options.append(controls.Option(label, str(choice.key), description, default=chosen, emoji=choice.emoji))
    maximum = min(value.maximum, len(options))
    select = controls.Select(tuple(options), destination, placeholder, value.minimum, maximum, not value.available)
    return SelectRealization(select, navigation=navigation, summaries=tuple(summaries) or None), binding
