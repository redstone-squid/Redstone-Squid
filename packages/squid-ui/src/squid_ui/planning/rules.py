"""Replace `Styled` scopes with the presentations their rules describe.

Rules run on expanded trees at the start of planning. Applying them during component
expansion would copy component output into several forms, which incremental renders
could not then update in place.
"""

from collections.abc import Callable
from dataclasses import dataclass, field, replace
from functools import partial
from typing import Any, cast

from squid_ui.authoring.adaptations import Paged
from squid_ui.authoring.presentations import (
    Alternative,
    Alternatives,
    Correspondence,
    Omission,
    Replacement,
    SemanticRef,
    TextPresentation,
    equivalent,
)
from squid_ui.authoring.semantic import (
    AnyLayoutNode,
    Contextual,
    Document,
    Fields,
    Items,
    List,
    Navigation,
    Note,
    Paginated,
    Paragraph,
    Quote,
    Table,
)
from squid_ui.authoring.traversal import map_layout_children
from squid_ui.content.text import Localization, Text, TextLike, restyle
from squid_ui.errors import LayoutInvariantError
from squid_ui.paths import Position, Step
from squid_ui.planning.interaction_semantics import interaction_changes
from squid_ui.planning.semantic_correspondence import check_alternative, interaction, natural_matches
from squid_ui.planning.semantic_index import _key, semantic_graph
from squid_ui.rules import ORIGINAL, DefaultsRule, Offered, OfferRule, RuleUse, ShowRule, Styled, TextRule
from squid_ui.selectors import index_tree, query
from squid_ui.selectors.core import Selector
from squid_ui.target_types import Structure

# Nodes that remember a reader's position under their key.
_STATEFUL = (Paged, Paginated, List, Items, Navigation)

type Nodes = tuple[AnyLayoutNode, ...]


def lower_rules[RenderTargetT](
    document: Document[RenderTargetT], localization: Localization, *, scope: str = ""
) -> tuple[Document[RenderTargetT], tuple[RuleUse, ...]]:
    """Apply every rule in a document and describe where each one matched.

    Returns the same document when it has no `Styled` node. ``scope`` separates
    generated keys when parts of one document are lowered at different times.
    """
    if not _has_rules(document):
        return document, ()
    lowering = _Lowering(localization, scope)
    children = tuple(
        result for index, node in enumerate(document.children) for result in lowering.lower(node, str(index))
    )
    return replace(document, children=children), tuple(lowering.uses)


def _has_rules(root: object) -> bool:
    pending = [root]
    while pending:
        node = pending.pop()
        if isinstance(node, Styled):
            return True
        pending.extend(child for _, child in Structure.children(node))
    return False


def _edges(node: object) -> list[tuple[str, object]]:
    """Every child edge, looking through nested scopes and into authored alternatives."""
    edges: list[tuple[str, object]] = []
    for name, child in Structure.children(node):
        edges.extend(_edges(child) if isinstance(child, Styled) else ((name, child),))
    return edges


class _Matches:
    """Find the nodes of one scope that its selectors match, during a depth-first walk."""

    def __init__(self, roots: Nodes, localization: Localization) -> None:
        self.localization = localization
        flat = [child for node in roots for child in _flatten(node)]
        self.tree = index_tree(flat, children=_edges)
        # One object can occur in several places, so each visit takes the next occurrence.
        self._remaining: dict[int, list[int]] = {}
        for match in reversed(self.tree.matches):
            self._remaining.setdefault(id(match.node), []).append(match._index)

    def find(self, selector: Selector[Any]) -> frozenset[int]:
        return frozenset(match._index for match in query(self.tree, selector, localization=self.localization).all())

    def enter(self, node: object, parent: int | None) -> int | None:
        """The index of ``node`` below ``parent``; each occurrence is entered once, parents first."""
        remaining = self._remaining.get(id(node), [])
        start, end = (-1, len(self.tree.matches)) if parent is None else (parent, self.tree.ends[parent])
        found = next((index for index in reversed(remaining) if start < index < end), None)
        if found is not None:
            remaining.remove(found)
        return found


def _flatten(node: AnyLayoutNode) -> Nodes:
    if isinstance(node, Styled):
        return tuple(result for child in node.children for result in _flatten(child))
    return (node,)


def _name(node: AnyLayoutNode, position: str) -> Step:
    """The node's key, or where it is when it has none."""
    return Position(position) if (key := _key(node)) is None else key


@dataclass(frozen=True, slots=True)
class _OfferScope:
    """The offer rules of one `Styled` node, with the matches each one found."""

    identity: str
    matches: _Matches
    rules: tuple[tuple[OfferRule, frozenset[int]], ...]


@dataclass(frozen=True, slots=True)
class _Position:
    """An enclosing scope and the nearest indexed ancestor inside it."""

    scope: _OfferScope
    parent: int | None = None


@dataclass(slots=True)
class _Lowering:
    localization: Localization
    scope: str
    uses: list[RuleUse] = field(default_factory=list)
    names: dict[str, dict[tuple[str, int], int]] = field(default_factory=dict)

    def lower(self, node: AnyLayoutNode, path: str) -> list[AnyLayoutNode]:
        return [result for shown in self._shown(node, path) for result in self._offers(shown, path, ())]

    def _shown(self, node: AnyLayoutNode, path: str) -> list[AnyLayoutNode]:
        """Apply the rules that always replace content, innermost scope first."""
        node = map_layout_children(node, path, self._shown)
        if not isinstance(node, Styled):
            return [node]
        children = node.children
        for rule in node.rules:
            match rule:
                case ShowRule():
                    children = self._replaced(rule, children, path)
                case DefaultsRule():
                    children = _each(partial(self._filled, rule), children, path)
                case TextRule():
                    children = _each(partial(_restyled, rule), children, path)
        offers = tuple(rule for rule in node.rules if isinstance(rule, OfferRule))
        return [replace(node, children=children, rules=offers)] if offers else list(children)

    def _filled(self, rule: DefaultsRule, node: AnyLayoutNode, path: str) -> AnyLayoutNode:
        if not isinstance(node, rule.kind):
            return node
        # `defaults` checked that this class has DEFAULTS, so it is a dataclass that records unset arguments.
        target = cast(Any, node)
        if not (names := target.unset & rule.values.keys()):
            return node
        self.uses.append(RuleUse(rule.name, _name(node, path)))
        return replace(target, unset=target.unset - names, **{name: rule.values[name] for name in names})

    def _replaced(self, rule: ShowRule, nodes: Nodes, path: str) -> Nodes:
        matches = _Matches(nodes, self.localization)
        matched = matches.find(rule.selector)

        def visit(node: AnyLayoutNode, node_path: str, parent: int | None) -> list[AnyLayoutNode]:
            if isinstance(node, Contextual):
                return [node]
            index = matches.enter(node, parent)
            below = parent if index is None else index
            node = map_layout_children(node, node_path, lambda child, child_path: visit(child, child_path, below))
            if index not in matched or (shown := rule.build(node)) is None:
                return [node]
            _check_behavior(rule, node, shown)
            self.uses.append(RuleUse(rule.name, _name(node, node_path)))
            return [shown]

        return tuple(result for i, node in enumerate(nodes) for result in visit(node, f"{path}.{i}", None))

    def _choice_key(self, scope: _OfferScope, index: int) -> str:
        """Name a form after its rule, numbering rules that share a name across the document."""
        name, identity = scope.rules[index][0].name, (scope.identity, index)
        known = self.names.setdefault(name, {})
        number = known.setdefault(identity, len(known) + 1)
        return name if number == 1 else f"{name}#{number}"

    def _offers(self, node: AnyLayoutNode, path: str, scopes: tuple[_Position, ...]) -> list[AnyLayoutNode]:
        if isinstance(node, Styled):
            matches = _Matches(node.children, self.localization)
            scope = _OfferScope(
                f"{self.scope}{path}",
                matches,
                tuple((rule, matches.find(rule.selector)) for rule in node.rules if isinstance(rule, OfferRule)),
            )
            return [
                result
                for index, child in enumerate(node.children)
                for result in self._offers(child, f"{path}.{index}", (_Position(scope), *scopes))
            ]
        if isinstance(node, Contextual | Alternatives):
            # Generated content replaces a contextual node's children, and an authored group
            # already lists its forms. Scopes inside either still need lowering.
            scopes = ()
        inside: list[_Position] = []
        forms: list[tuple[str, OfferRule]] = []
        for position in scopes:
            found = position.scope.matches.enter(node, position.parent)
            inside.append(_Position(position.scope, position.parent if found is None else found))
            forms.extend(
                (self._choice_key(position.scope, index), rule)
                for index, (rule, matched) in enumerate(position.scope.rules)
                if found in matched
            )
        below = tuple(inside)
        original = map_layout_children(node, path, lambda child, child_path: self._offers(child, child_path, below))
        choices: list[Alternative[Any, Any]] = []
        key = _name(node, f"offer:{self.scope}{path}")
        for choice_key, rule in forms:
            if (form := rule.build(node)) is not None:
                choices.append(self._form(rule, original, form, choice_key, len(choices) + 1, path))
                self.uses.append(RuleUse(rule.name, key, choice_key))
        if not choices:
            return [original]
        first: Alternative[Any, Any] = Alternative(original, ORIGINAL, equivalent())
        return [Alternatives(original, (first, *choices), key)]

    def _form(
        self, rule: OfferRule, original: AnyLayoutNode, form: Offered, key: str, preference: int, path: str
    ) -> Alternative[Any, Any]:
        lowered = self.lower(form.node, f"{path}@{key}")
        if len(lowered) != 1:
            message = f"rule {rule.name!r} must offer exactly one node"
            raise LayoutInvariantError(message)
        try:
            choice = Alternative(
                lowered[0],
                key,
                form.fidelity,
                preference,
                form.correspondence or _correspondence(original, form.fidelity.effects, lowered[0]),
            )
            check_alternative(Alternatives(original, (choice,)), choice)
        except LayoutInvariantError as error:
            message = f"rule {rule.name!r}: {error}"
            raise LayoutInvariantError(message) from error
        return choice


def _each(change: Callable[[AnyLayoutNode, str], AnyLayoutNode], nodes: Nodes, path: str) -> Nodes:
    """Change every node, children first, except in content that is generated later."""

    def visit(node: AnyLayoutNode, node_path: str) -> list[AnyLayoutNode]:
        if isinstance(node, Contextual):
            return [node]
        return [change(map_layout_children(node, node_path, visit), node_path)]

    return tuple(result for i, node in enumerate(nodes) for result in visit(node, f"{path}.{i}"))


def _restyled(rule: TextRule, node: AnyLayoutNode, _path: str) -> AnyLayoutNode:
    def change(text: TextLike) -> Text:
        return restyle(text, rule.pattern, rule.style)

    match node:
        case Paragraph() | Note() | Quote():
            return replace(node, content=change(node.content))
        case List():
            return replace(
                node,
                items=tuple(
                    replace(item, content=change(item.content), fallbacks=tuple(map(change, item.fallbacks)))
                    for item in node.items
                ),
            )
        case Fields():
            return replace(
                node,
                fields=tuple(
                    replace(entry, value=change(entry.value), fallbacks=tuple(map(change, entry.fallbacks)))
                    for entry in node.fields
                ),
            )
        case Table():
            return replace(node, rows=tuple(replace(row, cells=tuple(map(change, row.cells))) for row in node.rows))
        case _:
            return node


def _behavior(node: AnyLayoutNode) -> dict[tuple[type, Step], Any]:
    """The controls and pagers inside a node, by the key that identifies each one."""
    return {
        (type(unit.value), unit.reference.keys[-1]): unit.value
        for unit in semantic_graph(node).units.values()
        if interaction(unit.value) is not None or isinstance(unit.value, _STATEFUL)
    }


def _check_behavior(rule: ShowRule, before: AnyLayoutNode, after: AnyLayoutNode) -> None:
    try:
        old, new = _behavior(before), _behavior(after)
    except LayoutInvariantError as error:
        message = f"rule {rule.name!r}: {error}"
        raise LayoutInvariantError(message) from error
    changed = sorted((key for _, key in old.keys() ^ new.keys()), key=str)
    changed.extend(key for (kind, key), value in old.items() if (kind, key) in new and _differs(value, new[kind, key]))
    if changed:
        message = f"rule {rule.name!r} changed the behavior of {', '.join(repr(str(key)) for key in changed)}"
        raise LayoutInvariantError(message)


def _differs(before: Any, after: Any) -> bool:
    if interaction(before) is not None:
        return bool(interaction_changes(before, after))
    return any(getattr(before, name, None) != getattr(after, name, None) for name in ("page", "opened", "current"))


def _correspondence(
    original: AnyLayoutNode, effects: tuple[object, ...], form: AnyLayoutNode
) -> tuple[Correspondence, ...]:
    """Map text without a matching key to all of the original's unmatched, unomitted text.

    Controls are left out. One that no longer matches by key must fail validation.
    """
    source, presentation = semantic_graph(original), semantic_graph(form)
    dropped = {
        unit for effect in effects if isinstance(effect, Omission | Replacement) for unit in source.atoms(effect.source)
    }
    text = {ref for ref in source.leaves if interaction(source.units[ref].value) is None} - dropped
    unmatched = []
    matched = set()
    for target in presentation.leaves:
        value = presentation.units[target].value
        if isinstance(value, TextPresentation) or interaction(value) is not None:
            continue
        found = natural_matches(source, presentation, target)
        if len(found) == 1:
            matched.update(found)
        else:
            unmatched.append(target)
    covered = tuple(sorted(text - matched or text, key=SemanticRef.order))
    return tuple(Correspondence(target, covered) for target in unmatched) if covered else ()
