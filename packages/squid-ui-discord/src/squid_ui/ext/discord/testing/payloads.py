"""Inspect serialized component payloads and check supported Discord limits."""

from collections.abc import Iterator
from typing import Any

import discord
from squid_ui.ext.discord.limits import COMPONENT_LIMITS, LIMITS, ComponentLimits, V2Limits
from squid_ui.selectors import query as query_tree
from squid_ui.selectors import select

type ComponentPayload = dict[str, Any]


type BuiltView = discord.ui.LayoutView | discord.ui.View | list[ComponentPayload]
"""A built native view or an already serialized payload."""


def _payload_children(node: object) -> Iterator[tuple[str, object]]:
    """Serialized component edges; options and gallery items are metadata, not components."""
    if not isinstance(node, dict):
        return
    for index, component in enumerate(node.get("components", [])):
        yield f"components.{index}", component
    if node.get("type") == 24:
        for index, item in enumerate(node["items"]):
            yield from ((f"items.{index}.components.{at}", child) for at, child in enumerate(item["components"]))
    if node.get("type") == 25:
        for index, group in enumerate(node["groups"]):
            yield from ((f"groups.{index}.components.{at}", child) for at, child in enumerate(group["components"]))
    for name in ("accessory", "component"):
        if (nested := node.get(name)) is not None:
            yield name, nested


def iter_component_payloads(components: list[ComponentPayload]) -> Iterator[ComponentPayload]:
    """Yield every serialized component occurrence in depth-first order.

    Only component edges are followed. Repeated references count at each placement,
    while ancestor cycles raise ValueError instead of recursing indefinitely.
    """
    for match in query_tree(components, select(dict), children=_payload_children).all():
        yield match.node


def _check_string(problems: list[str], component: ComponentPayload, key: str, limit: int, where: str) -> None:
    value = component.get(key)
    if isinstance(value, str) and len(value) > limit:
        problems.append(f"{where} {key} is {len(value)} chars (limit {limit})")


def _control_problems(components: list[ComponentPayload], limits: ComponentLimits) -> list[str]:
    problems = list(limits.custom_id_problems(component.get("custom_id") for component in components))
    for component in components:
        match component.get("type"):
            case 1:
                items = component.get("components", [])
                if any(item.get("type") in {3, 5, 6, 7, 8} for item in items):
                    if len(items) != 1:
                        problems.append("a select must occupy its own row")
                elif len(items) > limits.row_buttons:
                    problems.append(f"row holds {len(items)} buttons (limit {limits.row_buttons})")
            case 2:
                # discord.py omits an empty button ID during serialization.
                if component.get("style") in {1, 2, 3, 4} and not isinstance(component.get("custom_id"), str):
                    problems.append("interactive button is missing its custom id")
                if component.get("style") == 5 and (problem := limits.link_problem(component.get("url"))):
                    problems.append(problem)
                for name, used, cap in limits.button_overflows(component.get("label"), component.get("url")):
                    problems.append(f"{name} is {used} chars (limit {cap})")
            case 26:
                if (component.get("style") == 3) == ("custom_id" in component):
                    problems.append("overflow item needs either a custom id or a link")
                for name, used, cap in limits.button_overflows(component.get("label"), component.get("url")):
                    problems.append(f"{name} is {used} chars (limit {cap})")
            case 3 | 5 | 6 | 7 | 8 | 21 | 22:
                options = component.get("options", [])
                kind = "radio" if component["type"] == 21 else "checkboxes" if component["type"] == 22 else "select"
                if kind != "select":
                    if len(options) > limits.modal_group_options:
                        problems.append(f"{len(options)} modal options exceed {limits.modal_group_options}")
                else:
                    for name, used, cap in limits.select_overflows(component.get("placeholder"), len(options)):
                        problems.append(f"{name} is {used} (limit {cap})")
                static = kind != "select" or component["type"] == 3
                if problem := limits.selection_problem(
                    component.get("min_values"),
                    1 if kind == "radio" else component.get("max_values"),
                    sum(bool(option.get("default")) for option in options)
                    if static
                    else len(component.get("default_values", [])),
                    len(options) if static else None,
                    kind=kind,
                ):
                    problems.append(problem)
                for option in options:
                    for name, used, cap in limits.option_overflows(
                        option.get("label", ""), option.get("value", ""), option.get("description")
                    ):
                        problems.append(f"{name} is {used} chars (limit {cap})")
            case 4:
                _check_string(problems, component, "placeholder", limits.text_input_placeholder, "text input")
                max_length = component.get("max_length")
                if problem := limits.text_input_problem(component.get("min_length"), max_length):
                    problems.append(problem)
                cap = limits.text_input_value if max_length is None else min(max_length, limits.text_input_value)
                _check_string(problems, component, "value", cap, "text input")
            case 18:
                _check_string(problems, component, "label", limits.label_text, "label")
                _check_string(problems, component, "description", limits.label_description, "label")
            case 19:
                if problem := limits.file_upload_problem(component.get("min_values"), component.get("max_values")):
                    problems.append(problem)
    return problems


def payload_problems(components: list[ComponentPayload], *, limits: V2Limits = LIMITS) -> list[str]:
    """Report component bounds and ambiguous control IDs in a serialized message."""
    flattened = list(iter_component_payloads(components))
    problems = _control_problems(flattened, limits.components)

    if len(flattened) > limits.total_components:
        problems.append(f"{len(flattened)} components (limit {limits.total_components})")

    total_text = sum(len(c.get("content", "")) for c in flattened if c.get("type") == 10)
    if total_text > limits.total_text:
        problems.append(f"total display text is {total_text} chars (limit {limits.total_text})")

    for component in flattened:
        match component.get("type"):
            case 9:
                texts = component.get("components", [])
                if len(texts) > limits.section_texts:
                    problems.append(f"section holds {len(texts)} texts (limit {limits.section_texts})")
            case 12:
                items = component.get("items", [])
                if len(items) > limits.gallery_items:
                    problems.append(f"{len(items)} gallery items (limit {limits.gallery_items})")
                for item in items:
                    _check_string(problems, item, "description", limits.gallery_item_description, "gallery item")
            case 25:
                outline = [
                    (group.get("label"), [(item.get("label"), item.get("description")) for item in group["components"]])
                    for group in component["groups"]
                ]
                problems.extend(limits.overflow_problems(outline))
            case 24:
                items = component["items"]
                if not 1 <= len(items) <= limits.collapsible_items:
                    problems.append(f"{len(items)} collapsible items (expected 1-{limits.collapsible_items})")
                for item in items:
                    for name, used, cap in limits.collapsible_overflows(item["label"], item.get("description")):
                        problems.append(f"{name} is {used} chars (limit {cap})")
            case 11:
                _check_string(problems, component, "description", limits.gallery_item_description, "thumbnail")
    return problems


def modal_problems(payload: dict[str, Any], *, limits: ComponentLimits = COMPONENT_LIMITS) -> list[str]:
    """Report component bounds and ambiguous input IDs in a serialized modal."""
    problems: list[str] = []
    title = payload.get("title", "")
    if len(title) > limits.modal_title:
        problems.append(f"modal title is {len(title)} chars (limit {limits.modal_title})")
    components = payload.get("components", [])
    if len(components) > limits.modal_components:
        problems.append(f"modal holds {len(components)} components (limit {limits.modal_components})")
    problems.extend(limits.custom_id_problems((payload.get("custom_id"),)))
    flattened = list(iter_component_payloads(components))
    problems.extend(_control_problems(flattened, limits))
    for component in flattened:
        if component.get("type") == 10:
            _check_string(problems, component, "content", limits.modal_text, "modal display")
    return problems


def assert_within_limits(built: discord.ui.LayoutView | discord.ui.Modal, *, limits: V2Limits = LIMITS) -> None:
    """Check serialized component bounds and identifiers for a view or modal."""
    if isinstance(built, discord.ui.Modal):
        problems = modal_problems(built.to_dict(), limits=limits.components)
    else:
        problems = payload_problems(built.to_components(), limits=limits)
    assert not problems, "; ".join(problems)


def _payloads(built: BuiltView) -> list[ComponentPayload]:
    components = built if isinstance(built, list) else built.to_components()
    return list(iter_component_payloads(components))


def payload_texts(built: BuiltView) -> list[str]:
    """Every display text Discord will receive, in order.

    Reads the serialized payload rather than walking `discord.ui` objects. The two agree on
    content, but only this one keeps agreeing when discord.py changes how it builds the tree --
    and, unlike matching a substring against `str(view.to_components())`, it cannot pass
    because the string turned up in a custom id or a placeholder.
    """
    return [component["content"] for component in _payloads(built) if component.get("type") == 10]


def payload_labels(built: BuiltView) -> list[str]:
    """Every button label Discord will receive, in order."""
    return [component["label"] for component in _payloads(built) if component.get("type") == 2 and "label" in component]


def payload_custom_ids(built: BuiltView) -> list[str]:
    """Every custom id Discord will receive, in order, across every interactive component."""
    return [component["custom_id"] for component in _payloads(built) if "custom_id" in component]
