"""Validate shorthand children and collection entries for semantic factories."""

from collections.abc import Iterable, Mapping
from string.templatelib import Template
from typing import Literal, NoReturn, cast

from squid_i18n import Text
from squid_ui.authoring.semantic import LayoutNode, Paragraph, is_layout_node
from squid_ui.content.text import TextLike
from squid_ui.target_types import RenderTarget

type Conditional[ItemT] = ItemT | Literal[False] | None
"""One value, or an omitted one.

``None`` and ``False`` are skipped so ``cond and node`` composes directly. In a container's
child position an empty string is skipped too, because ``text and ui.paragraph(text)``
evaluates to ``""`` when the text is empty. ``True`` is deliberately *not* accepted:
``x and y`` evaluates to ``y`` or to the falsy ``x``, so a bare ``True`` can only come from a
mistake. The same narrowness makes ``count and node`` — which would render a literal ``0`` in
looser designs — a type error rather than a surprise.
"""

type ChildLike[RenderTargetT = RenderTarget, ContextT = object] = Conditional[
    LayoutNode[RenderTargetT, ContextT] | TextLike | Template
]
"""Anything acceptable in a container's child position; text is promoted to `Paragraph`.

`RenderTargetT` is what makes a nested dialect mistake a type error. A container factory solves it
from its children, so a `Panel` two levels down inside an otherwise portable document makes
the whole document `ComponentsV2Target`, and handing that to a classic target does not
type-check. See `docs/plans/squid-ui-redesign/spikes/73/` for the measurement that chose
plain inference over an overload ladder, and for the one case it does not catch.
"""


def _reject(value: object, location: str, expected: str) -> NoReturn:
    actual = "True" if value is True else type(value).__name__
    message = f"Expected {expected} at {location}, got {actual}."
    if value is True:
        message += " Use None or False to omit an entry."
    elif isinstance(value, Mapping):
        message += " To pass the values, unpack them with *mapping.values()."
    elif isinstance(value, Iterable) and not isinstance(value, str | Text | Template):
        message += " Unpack the entries with *entries."
    raise TypeError(message)


def _children[RenderTargetT = RenderTarget, ContextT = object](
    values: tuple[ChildLike[RenderTargetT, ContextT], ...], *, parameter: str = "children"
) -> tuple[LayoutNode[RenderTargetT, ContextT], ...]:
    collected: list[LayoutNode[RenderTargetT, ContextT]] = []
    for index, value in enumerate(values):
        if value is None or value is False or value == "":
            continue
        if isinstance(value, str | Text | Template):
            # A paragraph renders on every target, but its own annotation names the base
            # `RenderTarget`, so it cannot be spelled as satisfying an arbitrary one.
            collected.append(cast(LayoutNode[RenderTargetT, ContextT], Paragraph(Text(value))))
        elif is_layout_node(value):
            collected.append(value)
        else:
            _reject(value, f"{parameter}[{index}]", "a layout node or text")
    return tuple(collected)


def _collect[ItemT](values: Iterable[Conditional[ItemT]], kinds: tuple[type, ...]) -> tuple[ItemT, ...]:
    """Drop omitted entries and reject anything that is not one of `kinds`.

    `kinds` is the erased runtime table, not `type[ItemT]`: a generic entry such as `Item`
    has no runtime class per render target, so tying the two would solve `ItemT` to the erased class
    and lose the caller's.
    """
    collected: list[ItemT] = []
    for index, value in enumerate(values):
        if value is None or value is False:
            continue
        if isinstance(value, kinds):
            collected.append(value)
        else:
            _reject(value, f"index {index}", " or ".join(kind.__name__ for kind in kinds))
    return tuple(collected)
