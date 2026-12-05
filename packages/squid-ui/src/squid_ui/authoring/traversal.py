"""Structural traversal shared by component expansion and contextual planning."""

from collections.abc import Callable, Sequence
from dataclasses import replace
from typing import cast

from squid_ui.authoring.adaptations import Paged
from squid_ui.authoring.semantic import (
    Action,
    ActionRow,
    Actions,
    AnyLayoutNode,
    Choices,
    Contextual,
    Details,
    Download,
    EntityPicker,
    FormTrigger,
    Grid,
    Items,
    LayoutNode,
    Link,
    List,
    Media,
    Navigation,
    Paginated,
    PreparedSlot,
    Roster,
    RoutedAction,
    Table,
    Toggle,
)
from squid_ui.errors import LayoutInvariantError
from squid_ui.native import NativeValue
from squid_ui.target_types import Structure

type LayoutTransform[RenderTargetT, ContextT = object] = Callable[
    [LayoutNode[RenderTargetT, ContextT], str], Sequence[LayoutNode[RenderTargetT, ContextT]]
]


def map_layout_children[RenderTargetT, ContextT = object](
    node: LayoutNode[RenderTargetT, ContextT], path: str, transform: LayoutTransform[RenderTargetT, ContextT]
) -> LayoutNode[RenderTargetT, ContextT]:
    """Rebuild ``node`` after transforming each layout child its class declares in `Structure`.

    Sequence positions accept a transform that splices zero or more nodes. Singular positions
    require exactly one result. ``path`` is diagnostic only. When every child comes back
    unchanged, ``node`` itself is returned, so callers can rely on identity for reuse.
    """
    structure = Structure.of(node)
    updates: dict[str, object] = {}

    def many(
        children: tuple[LayoutNode[RenderTargetT, ContextT], ...], prefix: str
    ) -> tuple[LayoutNode[RenderTargetT, ContextT], ...] | None:
        """Return the transformed sequence, or None when it is unchanged."""
        mapped = tuple(
            result for index, child in enumerate(children) for result in transform(child, f"{prefix}.{index}")
        )
        same = len(mapped) == len(children) and all(new is old for new, old in zip(mapped, children, strict=True))
        return None if same else mapped

    def one(child: LayoutNode[RenderTargetT, ContextT], child_path: str) -> LayoutNode[RenderTargetT, ContextT]:
        mapped = tuple(transform(child, child_path))
        if len(mapped) != 1:
            message = f"{child_path}: this structural position requires exactly one node"
            raise LayoutInvariantError(message)
        return mapped[0]

    for field in structure.layout:
        value = getattr(node, field)
        if value is None:
            continue
        if isinstance(value, tuple):
            # Children positions join the path directly; other slots are named.
            if (mapped := many(value, path if field == "children" else f"{path}.{field}")) is not None:
                updates[field] = mapped
        elif (child := one(value, f"{path}.{field}")) is not value:
            updates[field] = child
    for field, child_field in structure.nested:
        records = getattr(node, field)
        rebuilt = []
        for index, record in enumerate(records):
            record_path = f"{path}.{field}.{index}"
            value = getattr(record, child_field)
            mapped = many(value, record_path) if isinstance(value, tuple) else one(value, record_path)
            rebuilt.append(record if mapped is None or mapped is value else replace(record, **{child_field: mapped}))
        if any(new is not old for new, old in zip(rebuilt, records, strict=True)):
            updates[field] = tuple(rebuilt)
    return cast(LayoutNode[RenderTargetT, ContextT], replace(node, **updates)) if updates else node  # type: ignore[arg-type]


# Nodes whose key identifies interaction or remembered state, so two embedded copies must not share it.
_SCOPED_KEYS = (
    Contextual,
    Details,
    Items,
    Paginated,
    Paged,
    List,
    Choices,
    EntityPicker,
    Navigation,
    Table,
    Grid,
    Roster,
    Media,
    FormTrigger,
    Toggle,
    Download,
)

type _Control = Action | Link | RoutedAction | Toggle | FormTrigger


def namespace_keys[RenderTargetT, ContextT = object](
    nodes: Sequence[LayoutNode[RenderTargetT, ContextT]], prefix: str
) -> tuple[LayoutNode[RenderTargetT, ContextT], ...]:
    """Scope the interaction keys of an embedded subtree under ``prefix``.

    Inserting a sibling component then cannot change the identity of any existing control.
    A `PreparedSlot` already carries its placement's keys and is left alone.
    """

    def control(item: _Control) -> _Control:
        return replace(item, key=f"{prefix}.{item.key}")

    def rewrite(node: AnyLayoutNode, _path: str = "") -> tuple[AnyLayoutNode]:
        if isinstance(node, PreparedSlot):
            return (node,)
        if isinstance(node, NativeValue):
            node = cast(AnyLayoutNode, node.semantics.namespace(node, prefix))
        match node:
            case ActionRow(controls=controls, key=key):
                key = f"{prefix}.{key}" if key is not None else None
                node = replace(node, key=key, controls=tuple(control(item) for item in controls))
            case Actions(items=items, key=key):
                node = replace(node, key=f"{prefix}.{key}", items=tuple(control(item) for item in items))
            case _ if isinstance(node, _SCOPED_KEYS):
                node = replace(node, key=f"{prefix}.{node.key}")
        return (map_layout_children(node, "$", rewrite),)

    # `rewrite` works over the erased union: it only rekeys, so the caller's target survives.
    return cast(tuple[LayoutNode[RenderTargetT, ContextT], ...], tuple(rewrite(node)[0] for node in nodes))
