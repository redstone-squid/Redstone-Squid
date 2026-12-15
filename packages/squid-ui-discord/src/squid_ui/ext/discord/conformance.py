"""Audit built Discord views and apply the available repairs in place.

Some violations, including duplicate custom IDs and excess component counts, have
no repair. A returned report does not mean the view is now valid. Renderers use
strict mode to reject any violation; fragment preflight uses the read-only audit
because it must not trim host-owned content.
"""

from typing import Any, cast

import discord
from discord.ui.select import BaseSelect
from squid_ui.errors import LimitViolationError
from squid_ui.ext.discord.inspection import Violation, ViolationCode, audit, select_problem
from squid_ui.ext.discord.limits import COMPONENT_LIMITS, ELLIPSIS, LIMITS, ComponentLimits, V2Limits

__all__ = ["ELLIPSIS", "LimitViolationError", "conform", "conform_modal", "trim"]

type Notes = list[str] | None


def _note(notes: Notes, message: str) -> None:
    """Record an intervention, unless the caller already knows about it."""
    if notes is not None:
        notes.append(message)


def trim(text: str, limit: int) -> str:
    """Trim to at most ``limit`` characters, marking any cut with a trailing ellipsis."""
    if len(text) <= limit:
        return text
    if limit <= 1:
        return ELLIPSIS if limit == 1 else ""
    return text[: limit - 1].rstrip() + ELLIPSIS


def conform(view: discord.ui.LayoutView, *, strict: bool = False, limits: V2Limits = LIMITS) -> list[str]:
    """Audit a view, apply supported repairs, and report the original violations.

    Repairs mutate the view even in strict mode. Unrepairable violations remain in the
    report, and the result is not audited again. Select option values may be truncated,
    so callers should not assume repaired identifiers retain their original meaning.

    Args:
        view: The built view to inspect and repair.
        strict: Raise LimitViolationError after repairs if any violation was found.
        limits: The limit table to enforce.

    Returns:
        Original violation messages, including issues that could not be repaired.
    """
    report = audit(view, limits=limits)
    for violation in report.violations:
        _repair(violation, view, limits)

    interventions = list(report.messages)
    if strict and interventions:
        raise LimitViolationError(interventions)
    return interventions


def _repair(violation: Violation, view: discord.ui.LayoutView, limits: V2Limits) -> None:
    """Apply the clamp `violation` describes, where it has one.

    Repairs are idempotent: `audit` reports one violation per broken value, so several may
    name the same item, and each helper clamps the whole item.
    """
    if not violation.repairable:
        return
    item = violation.item
    match violation.code:
        case ViolationCode.BUTTON_LABEL if isinstance(item, discord.ui.Button):
            if item.label is not None:
                item.label = trim(item.label, limits.components.button_label)
        case (
            ViolationCode.SELECT_PLACEHOLDER
            | ViolationCode.SELECT_OPTIONS
            | ViolationCode.OPTION_LABEL
            | ViolationCode.OPTION_VALUE
            | ViolationCode.OPTION_DESCRIPTION
        ) if isinstance(item, BaseSelect):
            _conform_select(item, limits.components)
        case ViolationCode.GALLERY_ITEMS | ViolationCode.GALLERY_ITEM_DESCRIPTION if isinstance(
            item, discord.ui.MediaGallery
        ):
            _conform_gallery(item, limits)
        case ViolationCode.TOTAL_TEXT:
            displays = [child for child in view.walk_children() if isinstance(child, discord.ui.TextDisplay)]
            _conform_text_budget(displays, limits)
        case _:
            pass


def conform_modal(
    modal: discord.ui.Modal, *, strict: bool = False, limits: ComponentLimits = COMPONENT_LIMITS
) -> list[str]:
    """Clamp ``modal`` in place to Discord's limits; same contract as :func:`conform`."""
    interventions = list(limits.custom_id_problems((modal.custom_id,)))
    interventions.extend(limits.custom_id_problems(getattr(item, "custom_id", None) for item in modal.walk_children()))

    if len(modal.title) > limits.modal_title:
        interventions.append(f"modal title {len(modal.title)} > {limits.modal_title}")
        modal.title = trim(modal.title, limits.modal_title)

    for child in modal.children:
        text_input: discord.ui.TextInput | None = None
        component: discord.ui.Item[Any] | None = None
        if isinstance(child, discord.ui.Label):
            if len(child.text) > limits.label_text:
                interventions.append(f"label text {len(child.text)} > {limits.label_text}")
                child.text = trim(child.text, limits.label_text)
            if child.description is not None and len(child.description) > limits.label_description:
                interventions.append(f"label description {len(child.description)} > {limits.label_description}")
                child.description = trim(child.description, limits.label_description)
            component = child.component
            if isinstance(component, discord.ui.TextInput):
                text_input = component
        elif isinstance(child, discord.ui.TextInput):
            text_input = child
        elif isinstance(child, discord.ui.TextDisplay) and len(child.content) > limits.modal_text:
            interventions.append(f"modal text display {len(child.content)} > {limits.modal_text}")
            child.content = trim(child.content, limits.modal_text)
        if text_input is not None:
            _conform_text_input(text_input, limits, interventions)
        elif isinstance(component, discord.ui.FileUpload):
            if problem := limits.file_upload_problem(component.min_values, component.max_values):
                interventions.append(problem)
        elif isinstance(component, BaseSelect):
            _conform_select(component, limits, interventions)
        elif isinstance(component, discord.ui.RadioGroup | discord.ui.CheckboxGroup):
            _conform_modal_options(component, limits, interventions)

    if strict and interventions:
        raise LimitViolationError(interventions)
    return interventions


def _conform_select(select: BaseSelect, limits: ComponentLimits, notes: Notes = None) -> None:
    options = select.options if isinstance(select, discord.ui.Select) else []
    for name, used, maximum in limits.select_overflows(select.placeholder, len(options)):
        if name == "select.options":
            _note(notes, f"{used} select options exceed {maximum}")
            options = options[:maximum]
        elif select.placeholder is not None:
            _note(notes, f"select placeholder {used} > {maximum}")
            select.placeholder = trim(select.placeholder, maximum)
    if notes is not None and (problem := select_problem(select, limits)):
        notes.append(problem)
    if isinstance(select, discord.ui.Select):
        for option in options:
            _conform_option(option, limits, notes)
        select.options = options


def _conform_option(
    option: discord.SelectOption | discord.CheckboxGroupOption | discord.RadioGroupOption,
    limits: ComponentLimits,
    notes: Notes,
) -> None:
    for name, used, maximum in limits.option_overflows(option.label, option.value, option.description):
        field = name.removeprefix("select.option.")
        _note(notes, f"option {field} {used} > {maximum}")
        match field:
            case "label":
                option.label = trim(option.label, maximum)
            case "value":
                # Option values are identifiers. Never add an ellipsis.
                option.value = option.value[:maximum]
            case "description" if option.description is not None:
                option.description = trim(option.description, maximum)


def _conform_modal_options(
    component: discord.ui.RadioGroup | discord.ui.CheckboxGroup,
    limits: ComponentLimits,
    notes: Notes = None,
) -> None:
    options = component.options
    bounds = (component.min_values, component.max_values) if isinstance(component, discord.ui.CheckboxGroup) else (1, 1)
    if problem := limits.selection_problem(
        *bounds,
        sum(option.default for option in options),
        len(options),
        kind="radio" if isinstance(component, discord.ui.RadioGroup) else "checkboxes",
    ):
        _note(notes, problem)
    if len(options) > limits.modal_group_options:
        _note(notes, f"{len(options)} modal options exceed {limits.modal_group_options}")
        options = options[: limits.modal_group_options]
    for option in options:
        _conform_option(option, limits, notes)
    if isinstance(component, discord.ui.CheckboxGroup):
        component.options = cast(list[discord.CheckboxGroupOption], options)
    else:
        component.options = cast(list[discord.RadioGroupOption], options)


def _conform_gallery(gallery: discord.ui.MediaGallery, limits: V2Limits, notes: Notes = None) -> None:
    items = gallery.items
    if len(items) > limits.gallery_items:
        _note(notes, f"{len(items)} gallery items exceed {limits.gallery_items}")
        items = items[: limits.gallery_items]
    changed = False
    for media_item in items:
        if media_item.description is not None and len(media_item.description) > limits.gallery_item_description:
            _note(
                notes,
                f"gallery item description {len(media_item.description)} > {limits.gallery_item_description}",
            )
            media_item.description = trim(media_item.description, limits.gallery_item_description)
            changed = True
    if changed or len(gallery.items) != len(items):
        gallery.items = items


def _conform_text_input(text_input: discord.ui.TextInput, limits: ComponentLimits, notes: Notes = None) -> None:
    cap = limits.text_input_value
    if text_input.max_length is not None and text_input.max_length > cap:
        _note(notes, f"text input max_length {text_input.max_length} > {cap}")
        text_input.max_length = cap
    if problem := limits.text_input_problem(text_input.min_length, text_input.max_length):
        _note(notes, problem)
    effective = text_input.max_length if text_input.max_length is not None else cap
    if text_input.default is not None and len(text_input.default) > effective:
        _note(notes, f"text input default {len(text_input.default)} > {effective}")
        text_input.default = trim(text_input.default, effective)
    if text_input.placeholder is not None and len(text_input.placeholder) > limits.text_input_placeholder:
        _note(notes, f"text input placeholder {len(text_input.placeholder)} > {limits.text_input_placeholder}")
        text_input.placeholder = trim(text_input.placeholder, limits.text_input_placeholder)


def _conform_text_budget(text_displays: list[discord.ui.TextDisplay], limits: V2Limits, notes: Notes = None) -> None:
    total = sum(len(td.content) for td in text_displays)
    if total <= limits.total_text:
        return
    _note(notes, f"total display text {total} > {limits.total_text}")
    # Allocate front to back so earlier content survives; every later node is still reserved
    # one character so no TextDisplay is ever emptied (Discord rejects empty content).
    used = 0
    for index, td in enumerate(text_displays):
        reserved_for_rest = len(text_displays) - index - 1
        allowed = max(1, limits.total_text - used - reserved_for_rest)
        if len(td.content) > allowed:
            td.content = trim(td.content, allowed)
        used += len(td.content)
