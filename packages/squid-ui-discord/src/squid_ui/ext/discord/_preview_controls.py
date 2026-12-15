"""HTML for Discord controls, retaining binding metadata without dispatching actions."""

import htpy as h

from squid_ui.chrome import default as default_chrome
from squid_ui.content.assets import http_url
from squid_ui.content.entity import EntityKind, EntityRef
from squid_ui.content.text import source_text
from squid_ui.ext.discord import scene


def _binding(
    node: scene.Button | scene.RoutedButton | scene.Select | scene.RoutedSelect | scene.EntitySelect,
) -> dict[str, h.Attribute]:
    if isinstance(node, scene.RoutedButton | scene.RoutedSelect):
        return {"data-route-id": node.route_id}
    attributes: dict[str, h.Attribute] = {"data-squid-action": node.action}
    if isinstance(node, scene.EntitySelect):
        attributes["data-squid-entity"] = node.entity_type.value
    attributes["data-squid-mode"] = node.mode.value
    return attributes


def _label(node: scene.Button | scene.RoutedButton | scene.Link) -> h.Node:
    return (
        (h.span(class_="squid-button__emoji")[node.emoji.name], " ") if node.emoji else None,
        node.label or "",
    )


def button(node: scene.Button | scene.RoutedButton | scene.PremiumButton) -> h.Element:
    if isinstance(node, scene.PremiumButton):
        return h.button(type="button", class_="squid-button squid-premium", disabled=True, data_sku_id=node.sku_id)[
            "Premium"
        ]
    return h.button(
        type="button",
        class_=f"squid-button squid-button--{node.style.value}",
        **_binding(node),
        disabled=node.disabled,
    )[_label(node)]


def link(node: scene.Link) -> h.Element:
    url = http_url(node.url)
    if url is None or node.disabled:
        return h.span(class_="squid-button squid-link", aria_disabled="true")[_label(node)]
    return h.a(class_="squid-button squid-link", href=url, rel="noopener noreferrer")[_label(node)]


def select(node: scene.Select | scene.RoutedSelect | scene.EntitySelect) -> h.Element:
    if isinstance(node, scene.EntitySelect):
        # Discord fills entity pickers from the guild. Preview only the selected mentions.
        has_defaults = bool(node.default_values)
        options = [h.option(value=str(ref.id), selected=True)[_mention(ref)] for ref in node.default_values]
    else:
        has_defaults = any(option.default for option in node.options)
        options = [
            h.option(value=option.value, selected=option.default, title=option.description)[
                (option.emoji.name + " ") if option.emoji else "", option.label
            ]
            for option in node.options
        ]
    multiple = node.max_values > 1
    clearable = not multiple and node.min_values == 0
    prompt = None
    if node.placeholder is not None or clearable:
        prompt = h.option(value="", disabled=not clearable, selected=not multiple and not has_defaults)[
            node.placeholder or source_text(default_chrome.unanswered)
        ]
    elif not has_defaults and not multiple:
        # Without a placeholder the browser would select the first real option.
        prompt = h.option(value="", disabled=True, selected=True, hidden=True)
    return h.select(
        class_="squid-select",
        **_binding(node),
        data_squid_min=node.min_values,
        data_squid_max=node.max_values,
        aria_label=node.placeholder or (node.route_id if isinstance(node, scene.RoutedSelect) else node.action),
        multiple=multiple,
        disabled=node.disabled,
    )[prompt, options]


def _mention(ref: EntityRef) -> str:
    prefix = {EntityKind.USER: "@", EntityKind.ROLE: "@&", EntityKind.CONVERSATION: "#"}[ref.kind]
    return f"<{prefix}{ref.id}>"
