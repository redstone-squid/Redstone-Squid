"""Structural traversal shared by component expansion and contextual planning."""

from collections.abc import Callable, Sequence
from dataclasses import replace
from typing import cast

from squid_ui.authoring.semantic import LayoutNode
from squid_ui.errors import LayoutInvariantError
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
