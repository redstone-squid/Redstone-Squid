"""Index authored element references and their placement-local selector keys."""

from collections.abc import Callable
from dataclasses import dataclass
from functools import cached_property
from typing import Any

from squid_ui.authoring.presentations import SemanticRef
from squid_ui.authoring.semantic import Choice, Choices, ComponentPlacement
from squid_ui.content.text import NEUTRAL, Localization
from squid_ui.errors import LayoutError
from squid_ui.layout import ElementRef, RegionRef
from squid_ui.planning.semantic_index import SemanticGraph
from squid_ui.selectors import Match, Query, Selector, TreeIndex, query, select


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
    def index(self) -> TreeIndex:
        positions = {ref: i for i, ref in enumerate(self.references)}
        matches: list[Match[object]] = []
        parents: list[int | None] = []
        ends: list[int] = []
        for i, reference in enumerate(self.references):
            unit = self._graph.units[reference]
            key = reference.keys[-1]
            key = None if key.startswith("@") else key
            parent = positions[unit.parent] if unit.parent is not None else None
            owner = "$"
            if parent is not None:
                ancestor = matches[parent]
                owner = ancestor.node.placement if isinstance(ancestor.node, ComponentPlacement) else ancestor.owner
            assert owner is not None
            qualified = key
            if key is not None and owner != "$":
                if key.startswith(f"{owner}."):
                    key = key[len(owner) + 1 :]
                else:
                    qualified = f"{owner}.{key}"
            matches.append(Match(unit.value, "/".join(reference.keys), owner, key, qualified, i, self._token))
            parents.append(parent)
            ends.append(i + 1)
        for i in range(len(ends) - 1, -1, -1):
            if (parent := parents[i]) is not None:
                ends[parent] = max(ends[parent], ends[i])
        return TreeIndex.capture(tuple(matches), tuple(parents), tuple(ends), self._token)

    def elements[T](
        self, target: ElementRef[T], *, owner: str | None = None, within: RegionRef | None = None
    ) -> tuple[SemanticRef, ...]:
        """Resolve authored keys in a component placement or beneath a region."""
        # A menu is a single semantic node even when its options span several parts.
        matches = query(self.index, select(Choices if target.kind is Choice else target.kind)).all()
        found: list[SemanticRef] = []
        for match in matches:
            reference = self.references[match._index]
            if owner is not None and owner != match.owner:
                continue
            if within is not None and reference.keys[: len(within.keys)] != within.keys:
                continue
            # Placements qualify a list or menu key, leaving the item key alone.
            qualified = (f"{owner}.{target.keys[0]}", *target.keys[1:])
            suffixes = (target.keys, qualified) if owner and owner != "$" else (target.keys,)
            if target.kind is Choice and isinstance(match.node, Choices):
                for choice in match.node.choices:
                    keys = (*reference.keys, choice.key)
                    if keys[-len(target.keys) :] in suffixes:
                        found.append(SemanticRef(keys))
                continue
            if reference.keys[-len(target.keys) :] in suffixes or (
                len(target.keys) == 1 and match.key == target.keys[0]
            ):
                found.append(reference)
        return tuple(found)

    def element(self, target: tuple[str, ...] | Match[Any], *, owner: str | None = None) -> SemanticRef | None:
        """Find the one element with these keys, or None. A menu option counts if nothing else has its key."""
        if isinstance(target, Match):
            return self.references[self.index.index(target)]
        if (exact := SemanticRef(target)) in self._graph.units:
            return exact
        *around, key = target

        def nested(reference: SemanticRef) -> bool:
            # Skip levels without a key, such as `.truncate()`. Placements qualify some keys.
            parents = iter(reference.keys[:-1])
            return all(any(part in (name, f"{owner}.{name}") for part in parents) for name in around)

        found = tuple(filter(nested, self.elements(ElementRef(object, (key,)), owner=owner))) or tuple(
            filter(nested, self.elements(ElementRef(Choice, (key,)), owner=owner))
        )
        if len(found) > 1:
            paths = ", ".join("/".join(reference.keys) for reference in found)
            message = f"several elements have the key {'/'.join(target)}; add the key of one around it: {paths}"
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
