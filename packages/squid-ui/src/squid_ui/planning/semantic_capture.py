"""Index authored element references and their placement-local selector keys."""

from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from functools import cached_property
from typing import Any

from squid_ui.authoring.presentations import SemanticRef
from squid_ui.authoring.semantic import Choice, Choices, ComponentPlacement
from squid_ui.content.text import NEUTRAL, Localization
from squid_ui.errors import LayoutError
from squid_ui.layout import ElementRef, RegionRef
from squid_ui.paths import ROOT, ComponentPath, Key, path_text
from squid_ui.planning.semantic_index import SemanticGraph
from squid_ui.refs import Pointer, Ref
from squid_ui.selectors import Match, Query, Selector, TreeIndex, query


class SemanticCapture:
    """A canonical graph index, independent of the target representation's shape."""

    def __init__(
        self, graph: SemanticGraph[Any, Any], consume: Callable[[int], None], localization: Localization = NEUTRAL
    ) -> None:
        self.localization = localization
        self.references = tuple(graph.units)
        self._graph = graph
        self._token = object()
        # Reserve the indexing work during planning even if inspection happens after delivery.
        consume(len(self.references))

    @cached_property
    def _positions(self) -> Mapping[SemanticRef, int]:
        return {reference: i for i, reference in enumerate(self.references)}

    @cached_property
    def index(self) -> TreeIndex:
        matches: list[Match[object]] = []
        parents: list[int | None] = []
        ends: list[int] = []
        for i, reference in enumerate(self.references):
            unit = self._graph.units[reference]
            key = reference.keys[-1]
            parent = self._positions[unit.parent] if unit.parent is not None else None
            owner = ROOT
            if parent is not None:
                ancestor = matches[parent]
                owner = ancestor.node.placement if isinstance(ancestor.node, ComponentPlacement) else ancestor.owner
            assert owner is not None
            scope = (*unit.scope.scope, *unit.scope.path)
            matches.append(
                Match[object].of(
                    unit.value,
                    path_text(reference.keys),
                    owner=owner,
                    scope=scope,
                    key=key,
                    index=i,
                    token=self._token,
                )
            )
            parents.append(parent)
            ends.append(i + 1)
        for i in range(len(ends) - 1, -1, -1):
            if (parent := parents[i]) is not None:
                ends[parent] = max(ends[parent], ends[i])
        return TreeIndex.capture(tuple(matches), tuple(parents), tuple(ends), self._token)

    @cached_property
    def _referenced(self) -> Mapping[Ref, tuple[tuple[SemanticRef, ComponentPath], ...]]:
        """Each element drawn with a ref, and the component placement it is in."""
        found: defaultdict[Ref, list[tuple[SemanticRef, ComponentPath]]] = defaultdict(list)
        for match, reference in zip(self.index.matches, self.references, strict=True):
            assert match.owner is not None
            if isinstance(ref := getattr(match.node, "ref", None), Ref):
                found[ref].append((reference, match.owner))
            if isinstance(match.node, Choices):
                # A menu is a single semantic node even when its options span several parts.
                for choice in match.node.choices:
                    if choice.ref is not None:
                        found[choice.ref].append((SemanticRef((*reference.keys, choice.key)), match.owner))
        return {ref: tuple(places) for ref, places in found.items()}

    def element(self, target: Pointer | Match[Any], *, owners: Iterable[ComponentPath] = ()) -> SemanticRef | None:
        """Find the element that `target` points at, or None if it was not drawn.

        A component drawn in several places repeats its refs. Then the first of `owners` that has it wins.
        """
        if isinstance(target, Match):
            return self.references[self.index.index(target)]
        ref, *keys = target if isinstance(target, tuple) else (target,)
        places = self._referenced.get(ref, ())
        if len(places) > 1:
            for owner in owners:
                if nearest := tuple(place for place in places if place[1] == owner):
                    places = nearest
                    break
        if len(places) > 1:
            paths = ", ".join(path_text(reference.keys) for reference, _ in places)
            message = f"several elements were drawn with ref={ref}: {paths}"
            raise LayoutError(message)
        if not places:
            return None
        found, owner = places[0]
        for key in keys:
            if (inside := self._inside(found, owner, key)) is None:
                return None
            found = inside
        return found

    def _inside(self, container: SemanticRef, owner: ComponentPath, key: Key) -> SemanticRef | None:
        """Find the element that `owner` gave this key, not looking into the others that it gave one."""
        if container not in self._positions:
            # Nothing is drawn inside an option of a menu.
            return None
        found: list[SemanticRef] = []
        start = i = self._positions[container]
        while i < self.index.ends[start]:
            match, reference = self.index.matches[i], self.references[i]
            if match.owner != owner:
                i = self.index.ends[i]
            elif i != start and match.key is not None:
                if match.key == key:
                    found.append(reference)
                i = self.index.ends[i]
            elif isinstance(match.node, Choices):
                found += [SemanticRef((*reference.keys, key)) for choice in match.node.choices if choice.key == key]
                i = self.index.ends[i]
            else:
                i += 1
        if len(found) > 1:
            paths = ", ".join(path_text(reference.keys) for reference in found)
            message = f"several elements have the key {key!r}: {paths}"
            raise LayoutError(message)
        return found[0] if found else None

    def has(self, reference: SemanticRef) -> bool:
        """Whether this layout has the element, which can be one option of a menu."""
        if reference in self._graph.units:
            return True
        menu = self._graph.units.get(SemanticRef(reference.keys[:-1]))
        return (
            menu is not None
            and isinstance(menu.value, Choices)
            and any(choice.key == reference.keys[-1] for choice in menu.value.choices)
        )

    def row(self, target: ElementRef[Any], within: RegionRef) -> SemanticRef | None:
        """Find a loaded row in the pager that shows its source."""
        found: list[SemanticRef] = []
        for match, reference in zip(self.index.matches, self.references, strict=True):
            if reference.keys[: len(within.keys)] != within.keys:
                continue
            if target.kind is Choice and isinstance(match.node, Choices):
                found += [
                    SemanticRef((*reference.keys, choice.key))
                    for choice in match.node.choices
                    if choice.key == target.key
                ]
            elif isinstance(match.node, target.kind) and match.key == target.key:
                found.append(reference)
        if len(found) > 1:
            message = f"several rows have the key {target.key!r}"
            raise LayoutError(message)
        return found[0] if found else None


@dataclass(frozen=True, slots=True)
class ScopeReader:
    """Answer layout queries over the captured references a scope contains."""

    capture: SemanticCapture
    members: frozenset[SemanticRef]
    consume: Callable[[int], None] | None = None

    def __call__[T](self, selector: Selector[T]) -> Query[T]:
        if self.consume is not None:
            self.consume(len(self.capture.references))
        membership = Selector[object](
            lambda _tree, index, _scope, _locale: self.capture.references[index] in self.members,
            "in captured layout scope",
        )
        return query(self.capture.index, selector.intersect(membership), localization=self.capture.localization)
