"""Inspect and query rendered component trees."""

from collections.abc import Iterable, Iterator, Mapping
from dataclasses import fields, is_dataclass
from string.templatelib import Template

from squid_ui.authoring.semantic import AnyLayoutNode
from squid_ui.content.text import NEUTRAL, Text, resolve_text
from squid_ui.runtime.definition import AnyComponent
from squid_ui.runtime.expansion import render_component_tree
from squid_ui.selectors import TreeIndex, index_tree

type Tree = object
"""Anything `walk` can inspect recursively."""


def walk(tree: Tree) -> Iterator[object]:
    """Yield each reachable dataclass once by identity, in depth-first traversal order.

    Traverse all dataclass fields, mapping values, and iterable items, including controls
    that the structural layout rewriter does not visit. Shared references and cycles are
    visited once; traversing an iterator consumes it.
    """
    yield from _walk(tree, set())


def _walk(value: object, seen: set[int]) -> Iterator[object]:
    if id(value) in seen:
        return
    if isinstance(value, str | bytes):
        return
    if is_dataclass(value) and not isinstance(value, type):
        seen.add(id(value))
        yield value
        for entry in fields(value):
            yield from _walk(getattr(value, entry.name, None), seen)
        return
    if isinstance(value, Mapping):
        seen.add(id(value))
        for item in value.values():
            yield from _walk(item, seen)
        return
    if isinstance(value, Iterable):
        seen.add(id(value))
        for item in value:
            yield from _walk(item, seen)


def _field_strings(tree: Tree, name: str) -> list[str]:
    found: list[str] = []
    for node in walk(tree):
        value = getattr(node, name, None)
        if value is not None and (isinstance(value, str | Text | Template) or hasattr(value, "content")):
            found.append(resolve_text(value, NEUTRAL).content)
    return found


def texts(tree: Tree) -> list[str]:
    """The resolved `content` of every node in `tree` that has one, in render order.

    Resolved against `text.NEUTRAL`, so a `Text` reads as its untranslated template. A test
    about translation wants `resolve_text` with a real `Localization`, not this.
    """
    return _field_strings(tree, "content")


def labels(tree: Tree) -> list[str]:
    """The resolved `label` of every control in `tree`, in render order."""
    return _field_strings(tree, "label")


def keys(tree: Tree) -> list[str]:
    """The `key` of every node in `tree` that carries one, in render order."""
    return [key for node in walk(tree) if isinstance(key := getattr(node, "key", None), str)]


def find_all[NodeT](tree: Tree, kind: type[NodeT], *, key: str | None = None) -> tuple[NodeT, ...]:
    """Every `kind` in `tree`, optionally narrowed to one key, in render order."""
    return tuple(
        node for node in walk(tree) if isinstance(node, kind) and (key is None or getattr(node, "key", None) == key)
    )


def find[NodeT](tree: Tree, kind: type[NodeT], *, key: str | None = None) -> NodeT:
    """Return the unique matching node, asserting when it is missing or ambiguous."""
    found = find_all(tree, kind, key=key)
    where = f"{kind.__name__}" + (f" keyed {key!r}" if key is not None else "")
    assert found, f"no {where} in this render; it holds {sorted(set(keys(tree)))}"
    assert len(found) == 1, f"{len(found)} of {where} in this render"
    return found[0]


def render_tree(component: AnyComponent) -> tuple[AnyLayoutNode, ...]:
    """Expand one component's layout without frontend loading, delivery, or lifecycle hooks."""
    return tuple(render_component_tree(component).nodes)


def render_index(component: AnyComponent) -> TreeIndex:
    """Render an authored query index with component placements and local keys.

    Like render_tree, this does not run frontend loading or lifecycle hooks.
    """
    return index_tree(render_component_tree(component))
