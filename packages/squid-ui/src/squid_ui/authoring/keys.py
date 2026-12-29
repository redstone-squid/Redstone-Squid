"""Name the elements that were drawn without a key."""

from collections import Counter
from collections.abc import Sequence
from dataclasses import fields, replace
from typing import Any, cast

from squid_i18n.text import source_text
from squid_ui.authoring.adaptations import Paged, Wrapper
from squid_ui.authoring.semantic import (
    ActionRow,
    Actions,
    AnyLayoutNode,
    FormTrigger,
    LayoutNode,
    List,
    Paginated,
    PreparedSlot,
    Press,
)
from squid_ui.authoring.traversal import SCOPED_KEYS, Control, map_layout_children
from squid_ui.errors import LayoutError
from squid_ui.interactions.ownership import Controlled
from squid_ui.scene.model import ActionMode

WRAPPED = "@wrapped:"
"""Precedes the key of the element that an adaptation such as `unbreakable()` wraps."""


def is_automatic(key: str) -> bool:
    """Whether `key` came from `fill_keys` rather than the author, with or without a component's prefix."""
    return key.rpartition(".")[2].startswith("@")


def kind(node: object) -> str:
    """What `node` is, ignoring adaptations around it, as in ``choices``."""
    while isinstance(node, Wrapper) and not isinstance(node, Paged):
        node = node.node
    return type(node).__name__.lower()


def fill_keys[RenderTargetT, ContextT = object](
    nodes: Sequence[LayoutNode[RenderTargetT, ContextT]],
) -> tuple[LayoutNode[RenderTargetT, ContextT], ...]:
    """Key each control and pager that has none by its kind and order, as in the second menu of the first section.

    Adding text or a button above a menu keeps its key. Adding another menu above it does not.
    """
    counts: Counter[tuple[str, str]] = Counter()
    # Named scopes by diagnostic path. A record's fields extend the scope of the node that holds it.
    scopes = {"": ""}

    def scope_of(path: str) -> str:
        rest = ""
        while path not in scopes:
            path, _, part = path.rpartition(".")
            rest = f"-{part}{rest}"
        return scopes[path] + rest

    def local(scope: str, node: object, key: str | None) -> str:
        if key:
            return f"{scope}/{key.replace('.', '-')}"
        name = kind(node)
        counts[scope, name] += 1
        return f"{scope}/{name}-{counts[scope, name] - 1}"

    def control(item: Control, scope: str) -> Control:
        name = local(scope, item, item.key)
        return item if item.key else replace(item, key=_automatic(item, name))

    def rewrite(node: AnyLayoutNode, path: str) -> tuple[AnyLayoutNode]:
        parent = scope_of(path.rpartition(".")[0])
        if isinstance(node, PreparedSlot):
            return (node,)
        if isinstance(node, Wrapper) and not isinstance(node, Paged):
            scopes[path] = parent
            return (map_layout_children(node, path, rewrite),)
        key = getattr(node, "key", None)
        scope = scopes[path] = local(parent, node, key if isinstance(key, str) else None)
        if isinstance(node, ActionRow):
            controls = tuple(control(item, scope) for item in node.controls)
            if any(new is not old for new, old in zip(controls, node.controls, strict=True)):
                node = replace(node, controls=controls)
        elif isinstance(node, Actions):
            items = tuple(control(item, scope) for item in node.items)
            if not key or any(new is not old for new, old in zip(items, node.items, strict=True)):
                node = replace(node, key=key or _automatic(node, scope), items=items)
        elif isinstance(node, SCOPED_KEYS) and not key:
            node = replace(node, key=_automatic(node, scope))
        return (map_layout_children(node, path, rewrite),)

    filled = tuple(rewrite(cast(AnyLayoutNode, node), f"{index}")[0] for index, node in enumerate(nodes))
    return cast(tuple[LayoutNode[RenderTargetT, ContextT], ...], filled)


def _automatic(node: Any, name: str) -> str:
    """The key made from `name`, unless `node` runs presses made on an older drawing.

    Its place may since belong to another control, which would then run instead.
    """
    owners = (getattr(node, field.name) for field in fields(node))
    policies = [owner.policy.mode for owner in owners if isinstance(owner, Controlled | Press)]
    if isinstance(node, FormTrigger):
        policies.append(node.spec.mode)
    if not isinstance(node, Paginated | Paged | List) and any(mode is not ActionMode.EXCLUSIVE for mode in policies):
        label = getattr(node, "label", None) or getattr(node, "placeholder", None)
        name = kind(node) if label is None else source_text(label, format="plain")
        message = f"{name!r} accepts presses made before a redraw, so it needs a key that says which control it is"
        raise LayoutError(message)
    return f"@{name.removeprefix('/')}"


__all__ = ["WRAPPED", "fill_keys", "is_automatic", "kind"]
