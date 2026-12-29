"""Occurrence indexes for authored UI and explicitly adapted trees."""

from bisect import bisect_left
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass
from threading import RLock
from types import MappingProxyType
from typing import Any, cast

from squid_ui.authoring import semantic as s
from squid_ui.authoring.semantic import Boundary
from squid_ui.paths import ROOT, ComponentPath, Key, Path, Step, authored
from squid_ui.runtime.definition import Component, Description
from squid_ui.runtime.tree import ComponentTree
from squid_ui.scene.model import QueryIndexOwner, SceneNode
from squid_ui.target_types import Structure

type Children = Callable[[object], Iterable[tuple[str, object]]]
"""An adapter yields named child edges in display order; it must not render or mutate nodes."""


def scene_children(node: object) -> Iterator[tuple[str, object]]:
    """Follow the display fields declared by a scene node."""
    if not isinstance(node, SceneNode):
        return
    for name in node.DISPLAY_FIELDS:
        yield from _scene_values(name, getattr(node, name))


def _scene_values(path: str, value: object) -> Iterator[tuple[str, object]]:
    if isinstance(value, tuple):
        for index, child in enumerate(value):
            yield from _scene_values(f"{path}.{index}", child)
    elif value is not None:
        yield path, value


def ui_children(node: object) -> Iterable[tuple[str, object]]:
    """The query edges each class declares in `Structure`, in display order.

    Application records, callbacks, and state ownership objects are leaves. Custom trees
    can also supply their own adapter to index_tree.
    """
    if isinstance(node, SceneNode):
        yield from scene_children(node)
        return
    yield from Structure.children(node, query_only=True)


@dataclass(frozen=True, slots=True)
class Match[T]:
    """One occurrence. Paths address this tree index, not identity across future renders.

    Nodes are original references, not deep copies; component state may subsequently change.
    `owner` is where the component that drew it is placed and `key` is the key it was given there.
    `qualified_key` is that key after the owner's path and the keys of any `ui.scope` around it.
    """

    node: T
    path: str
    owner: ComponentPath | None
    key: Key | None
    qualified_key: Path | None
    _index: int
    _token: object

    @classmethod
    def of(
        cls,
        node: T,
        path: str,
        *,
        owner: ComponentPath | None,
        scope: Path,
        key: Step | None,
        index: int,
        token: object,
    ) -> Match[T]:
        """Leave out a key that only says where the node is, except in the address of a component."""
        qualified = None if key is None else (*scope, key)
        if key is not None and not authored(key):
            key = None
            if not isinstance(node, Component | s.ComponentPlacement):
                qualified = None
        return cls(node, path, owner, cast(Key | None, key), qualified, index, token)

    def precedes(self, other: Match[Any]) -> bool:
        """Whether this occurrence precedes another in the same tree index's depth-first order.

        Ancestors precede their descendants. This does not imply a sibling relationship.
        Comparing different captures raises ValueError, even for the same underlying tree.
        """
        if self._token is not other._token:
            message = "ordering requires matches from the same tree index"
            raise ValueError(message)
        return self._index < other._index


@dataclass(frozen=True, slots=True)
class TreeIndex:
    """A fixed topology in depth-first order. Querying it never invokes render or lifecycle hooks."""

    matches: tuple[Match[object], ...]
    parents: tuple[int | None, ...]
    ends: tuple[int, ...]
    _token: object
    _types: Mapping[type, tuple[int, ...]]
    _keys: Mapping[tuple[str, object], tuple[int, ...]]

    def candidates(self, kind: type | None, key: tuple[str, object] | None, start: int, end: int) -> Iterable[int]:
        """Narrow to a stable type or captured key, preserving occurrence order."""
        choices: list[tuple[int, ...]] = []
        if kind is not None:
            choices.append(self._types.get(kind, ()))
        if key is not None:
            choices.append(self._keys.get(key, ()))
        if not choices:
            return range(start, end)
        indices = min(choices, key=len)
        return indices[bisect_left(indices, start) : bisect_left(indices, end)]

    def index(self, match: Match[Any]) -> int:
        if match._token is not self._token:
            msg = "scope belongs to a different tree index"
            raise ValueError(msg)
        return match._index

    @classmethod
    def capture(
        cls,
        matches: tuple[Match[object], ...],
        parents: tuple[int | None, ...],
        ends: tuple[int, ...],
        token: object,
    ) -> TreeIndex:
        """Index an adapter's depth-first occurrences and subtree boundaries."""
        by_type: dict[type, list[int]] = {}
        by_key: dict[tuple[str, object], list[int]] = {}
        for match in matches:
            for kind in type(match.node).__mro__:
                # Custom instance checks (including virtual ABC registrations) remain predicates.
                if type(kind) is type:
                    by_type.setdefault(kind, []).append(match._index)
            for name, value in (("key", match.key), ("qualified_key", match.qualified_key)):
                if value is not None:
                    by_key.setdefault((name, value), []).append(match._index)
        return cls(
            matches,
            parents,
            ends,
            token,
            MappingProxyType({kind: tuple(indices) for kind, indices in by_type.items()}),
            MappingProxyType({key: tuple(indices) for key, indices in by_key.items()}),
        )


_INDEX_LOCK = RLock()


def index_tree(tree: object, *, children: Children = ui_children) -> TreeIndex:
    """Index existing UI without rendering, reusing the index owned by each render.

    ComponentTree and Scene retain a lazy index for their fixed topology with the default
    adapter. Raw nodes, lists, native views, and custom adapters are indexed afresh.
    Reuse an explicit TreeIndex for shared scopes on those mutable representations.
    Values are references, not copies; predicates are evaluated again on each query.
    """
    if isinstance(tree, TreeIndex):
        if children is not ui_children:
            message = "children cannot change traversal of an existing tree index"
            raise ValueError(message)
        return tree
    if isinstance(tree, QueryIndexOwner) and children is ui_children:
        # A render may be inspected from different threads. Publish one occurrence identity.
        with _INDEX_LOCK:
            cached = getattr(tree, "_query_index", None)
            if isinstance(cached, tuple) and cached[0] == id(tree) and isinstance(cached[1], TreeIndex):
                return cached[1]
            indexed = _build_index(tree, children=children)
            object.__setattr__(tree, "_query_index", (id(tree), indexed))
            return indexed
    return _build_index(tree, children=children)


def _build_index(tree: object, *, children: Children) -> TreeIndex:
    rendered = tree if isinstance(tree, ComponentTree) else None
    if rendered is not None:
        if rendered.suspended or rendered.deferred:
            msg = "cannot inspect an incomplete component render"
            raise ValueError(msg)
        if ROOT not in rendered.authored_nodes or ROOT not in rendered.components:
            msg = "ComponentTree has no authored render data; inspect its nodes explicitly"
            raise ValueError(msg)
        roots: tuple[object, ...] = (rendered.components[ROOT],)
    else:
        roots = tuple(tree) if isinstance(tree, tuple | list) else (tree,)
    token = object()
    matches: list[Match[object]] = []
    parents: list[int | None] = []
    ends: list[int] = []
    active: set[int] = set()
    placements: set[ComponentPath] = set()

    def visit(
        node: object,
        path: str,
        parent: int | None,
        owner: ComponentPath | None,
        scope: Path = (),
        placement: ComponentPath | None = None,
    ) -> None:
        key: Step | None = getattr(node, "key", None)
        if isinstance(node, s.ComponentPlacement) and rendered is not None and rendered.query_nodes is not None:
            placement = node.placement
            if placement in placements:
                return
            placements.add(placement)
            node = rendered.components[placement]
        elif isinstance(node, Boundary):
            placement = (owner or ROOT).child(node.key)
            node = node.component
            if isinstance(node, Description) and rendered is not None:
                node = rendered.components.get(placement, node)
        elif isinstance(node, s.ComponentPlacement) and rendered is None:
            placement = node.placement
        elif isinstance(node, Component) and placement is None:
            key = node._composition_key
            placement = (owner or ROOT).child(key)
        if id(node) in active:
            msg = f"cycle in query tree at {path}"
            raise ValueError(msg)
        active.add(id(node))
        try:
            index = len(matches)
            matches.append(Match.of(node, path, owner=owner, scope=scope, key=key, index=index, token=token))
            parents.append(parent)
            ends.append(0)
            if isinstance(node, Component):
                if rendered is None or placement is None or placement not in rendered.authored_nodes:
                    msg = f"{path}: component requires an authored ComponentTree"
                    raise ValueError(msg)
                nodes = (
                    rendered.query_nodes.get(placement, rendered.authored_nodes[placement])
                    if rendered.query_nodes is not None
                    else rendered.authored_nodes[placement]
                )
                edges = ((str(i), value) for i, value in enumerate(nodes))
                owner = scope = placement
            else:
                if rendered is None and isinstance(node, s.ComponentPlacement):
                    owner = scope = node.placement
                elif isinstance(node, s.Scope) and key is not None:
                    scope = (*scope, key)
                edges = children(node)
            for edge, child in edges:
                visit(child, f"{path}/{edge}", index, owner, scope)
            ends[index] = len(matches)
        finally:
            active.remove(id(node))

    for index, root in enumerate(roots):
        visit(root, f"$/{index}", None, None, placement=ROOT if rendered is not None else None)
    return TreeIndex.capture(tuple(matches), tuple(parents), tuple(ends), token)
