"""Audit built Discord views and apply the available repairs in place.

Some violations, including duplicate custom IDs and excess component counts, have
no repair. A returned report does not mean the view is now valid. Renderers use
strict mode to reject any violation; fragment preflight uses the read-only audit
because it must not trim host-owned content.
"""

import discord
from discord.ui.select import BaseSelect
from squid_ui.errors import LimitViolationError
from squid_ui.ext.discord.inspection import Violation, ViolationCode, audit
from squid_ui.ext.discord.limits import ELLIPSIS, LIMITS, ComponentLimits, V2Limits

__all__ = ["ELLIPSIS", "LimitViolationError", "conform", "trim"]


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


def _conform_select(select: BaseSelect, limits: ComponentLimits) -> None:
    options = select.options if isinstance(select, discord.ui.Select) else []
    for name, _, maximum in limits.select_overflows(select.placeholder, len(options)):
        if name == "select.options":
            options = options[:maximum]
        elif select.placeholder is not None:
            select.placeholder = trim(select.placeholder, maximum)
    if isinstance(select, discord.ui.Select):
        for option in options:
            _conform_option(option, limits)
        select.options = options


def _conform_option(option: discord.SelectOption, limits: ComponentLimits) -> None:
    for name, _, maximum in limits.option_overflows(option.label, option.value, option.description):
        match name.removeprefix("select.option."):
            case "label":
                option.label = trim(option.label, maximum)
            case "value":
                # Option values are identifiers. Never add an ellipsis.
                option.value = option.value[:maximum]
            case "description" if option.description is not None:
                option.description = trim(option.description, maximum)


def _conform_gallery(gallery: discord.ui.MediaGallery, limits: V2Limits) -> None:
    items = gallery.items
    if len(items) > limits.gallery_items:
        items = items[: limits.gallery_items]
    changed = False
    for media_item in items:
        if media_item.description is not None and len(media_item.description) > limits.gallery_item_description:
            media_item.description = trim(media_item.description, limits.gallery_item_description)
            changed = True
    if changed or len(gallery.items) != len(items):
        gallery.items = items


def _conform_text_budget(text_displays: list[discord.ui.TextDisplay], limits: V2Limits) -> None:
    total = sum(len(td.content) for td in text_displays)
    if total <= limits.total_text:
        return
    # Allocate front to back so earlier content survives; every later node is still reserved
    # one character so no TextDisplay is ever emptied (Discord rejects empty content).
    used = 0
    for index, td in enumerate(text_displays):
        reserved_for_rest = len(text_displays) - index - 1
        allowed = max(1, limits.total_text - used - reserved_for_rest)
        if len(td.content) > allowed:
            td.content = trim(td.content, allowed)
        used += len(td.content)
