"""Shared content handling for high-level component machines."""

import re
from collections.abc import Iterable, Mapping
from string.templatelib import Template

from squid_ui.authoring.semantic import Conditional, LayoutNode, is_layout_node, omitted
from squid_ui.content.text import Text, TextLike, source_text
from squid_ui.factories import paragraph
from squid_ui.interactions.forms import ChoiceField, FormField, MultiChoiceField, ScaleField
from squid_ui.target_types import RenderTarget

type ContentLike[RenderTargetT: RenderTarget = RenderTarget, ContextT = object] = (
    LayoutNode[RenderTargetT, ContextT]
    | TextLike
    | Iterable[Conditional[LayoutNode[RenderTargetT, ContextT] | TextLike]]
)
"""Text, layout nodes, components, or a flat iterable of them that may omit entries like `ui.stack`.

The render-target type survives normalization: a V2-only child makes its containing widget
V2-only as well, so embedding it cannot silently erase that restriction.
"""


def normalize_content[RenderTargetT: RenderTarget, ContextT = object](
    value: ContentLike[RenderTargetT, ContextT], *, name: str
) -> tuple[LayoutNode[RenderTargetT, ContextT], ...]:
    """Normalize text, nodes, components, or a flat iterable into a tuple.

    Iterables are consumed immediately. Mappings and nested iterables are rejected.
    """
    if isinstance(value, str | Text | Template):
        return (paragraph(value),)
    if is_layout_node(value):
        return (value,)
    if isinstance(value, Mapping):
        message = f"{name} cannot be a mapping; unpack the content you meant"
        raise TypeError(message)
    if isinstance(value, Iterable):
        return tuple(
            _normalize_item(item, name=f"{name}[{index}]") for index, item in enumerate(value) if not omitted(item)
        )
    message = f"{name} must be a layout node, text value, Component, or iterable of those"
    raise TypeError(message)


def _normalize_item[RenderTargetT: RenderTarget, ContextT = object](
    value: LayoutNode[RenderTargetT, ContextT] | TextLike, *, name: str
) -> LayoutNode[RenderTargetT, ContextT]:
    """Normalize one member of an iterable content slot."""
    if isinstance(value, str | Text | Template):
        return paragraph(value)
    if is_layout_node(value):
        return value
    message = f"{name} is not a layout node, text value, or Component"
    raise TypeError(message)


def require_key(value: str, *, name: str) -> str:
    """Validate a key used to identify a machine or one of its destinations."""
    if not value:
        message = f"{name} must not be empty"
        raise ValueError(message)
    return value


def slug(value: TextLike) -> str:
    """Derive a readable fallback key for the short ``MenuEntry(label, content)`` form."""
    source = value.declaration.identifier if isinstance(value, Text) and value.declaration else source_text(value)
    result = re.sub(r"[\W_]+", "-", source.casefold()).strip("-")
    return result or "entry"


def answer_text(field: FormField[object], value: object) -> TextLike | None:
    """Use the reader's option labels in summaries, preserving deferred translations."""
    if value is None:
        return None
    formatted = field.format(value)
    if formatted is None or formatted == () or formatted == "":
        return None
    if isinstance(field, ChoiceField | MultiChoiceField):
        keys = set(formatted if isinstance(formatted, tuple) else (formatted,))
        return Text.join(", ", (option.label for option in field.options if option.key in keys))
    if isinstance(field, ScaleField) and isinstance(value, int):
        return field.label_for(value)
    if isinstance(formatted, bool):
        return field.chrome.on if formatted else field.chrome.off
    return Text.join(", ", formatted) if isinstance(formatted, tuple) else str(formatted)
