"""Prepare portable authoring nodes, delegating native vocabulary to the target."""

from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from typing import Any

from squid_ui import scene
from squid_ui.authoring import adaptations
from squid_ui.authoring import semantic as sem
from squid_ui.authoring.presentations import Alternatives, TextPresentation
from squid_ui.authoring.semantic import Document
from squid_ui.authoring.traversal import map_layout_children
from squid_ui.content.text import Localization, Text
from squid_ui.native import NativeNode, NativeTraits
from squid_ui.paths import Position
from squid_ui.planning.request import PlanRequest
from squid_ui.planning.semantic_index import UnsupportedSemanticError, semantic_graph
from squid_ui.planning.target import ExtensionAdapter, InputPolicy, NativeInput
from squid_ui.target_types import Renderable, RenderTarget


@dataclass(frozen=True, slots=True)
class RootRegion[RenderTargetT = RenderTarget](sem.Paginated[RenderTargetT]):
    """A keyed document's layout pages, using its existing public pager key."""


@dataclass(frozen=True, slots=True)
class PreparedComposition[RenderTargetT]:
    document: Document[RenderTargetT]
    limitation: str | None = None
    combinations: int = 1


@dataclass
class InputPreparation:
    """One traversal's shared constraints and search-size estimate.

    Native visitors call visit for their children, so portable wrappers, alternative
    selection, and work estimates have the same owner in every target.
    """

    policy: InputPolicy
    localization: Localization
    capabilities: frozenset[str]
    extensions: Mapping[str, ExtensionAdapter[Any, Any]]
    combinations: int = 1
    text_choices: int = 0
    shortening_depth: int = 0
    variant_index: int = 0
    native: NativeInput | None = field(init=False)

    def __post_init__(self) -> None:
        self.native = self.policy.native(self) if self.policy.native is not None else None

    def _visit_wrapper(self, wrapper: adaptations.Wrapper[Any]) -> Renderable[Any]:
        child = self.visit(wrapper.node)
        return wrapper if child is wrapper.node else replace(wrapper, node=child)

    def visit(self, node: Renderable[Any]) -> Renderable[Any]:
        match node:
            case sem.ChoiceWindow():
                self.combinations = max(self.combinations, len(node.children[-1].choices))
                return map_layout_children(node, "$", lambda child, _path: (self.visit(child),))
            case adaptations.Paged() | sem.List() | sem.Navigation():
                if isinstance(node, adaptations.Paged):
                    if node.chars is not None and not self.policy.character_axis:
                        msg = "Paged requires one shared character axis; use regions with this target's resource limits"
                        raise UnsupportedSemanticError(msg)
                    if node.page_size is None:
                        return self._visit_wrapper(node)
                    # The child's own estimate stands in for its unit count, such as a
                    # Lines node's entries, so fixed-size pages multiply the search.
                    outer, self.combinations = self.combinations, 1
                    child = self.visit(node.node)
                    pages = max(1, (self.combinations + node.page_size - 1) // node.page_size)
                    self.combinations = outer * pages
                    return node if child is node.node else replace(node, node=child)
                if isinstance(node, sem.List) and node.page_size is not None:
                    self.combinations *= max(1, (len(node.items) + node.page_size - 1) // node.page_size)
                if isinstance(node, sem.List) and (steps := sum(len(item.fallbacks) for item in node.items)):
                    self.combinations = max(self.combinations, len(node.items) + steps)
                return node
            case sem.Paginated():
                outer, self.combinations = self.combinations, 1
                prepared = map_layout_children(node, "$", lambda child, _path: (self.visit(child),))
                # Without a page size, each child may need its own page.
                pages = -(-len(node.children) // (node.page_size or 1))
                # Certifying a page family carries every earlier page's choices into the
                # next page's search, so work grows with the square of the page count.
                self.combinations = outer * max(self.combinations, pages * (pages // 4 + 8))
                return prepared
            case sem.Choices(rows=rows) if rows:
                self.combinations = max(self.combinations, len(node.choices))
                return node
            case sem.Lines():
                self.combinations = max(self.combinations, len(node.children))
                return node
            case sem.Items() | sem.Container() | sem.Details() | adaptations.OptionalContent() | sem.FallbackContent():
                return map_layout_children(node, "$", lambda child, _path: (self.visit(child),))
            case adaptations.Truncated() | adaptations.Spilled() | adaptations.BestEffort():
                self.shortening_depth += 1
                try:
                    return self._visit_wrapper(node)
                finally:
                    self.shortening_depth -= 1
            case adaptations.Intact():
                depth, self.shortening_depth = self.shortening_depth, 0
                try:
                    return self._visit_wrapper(node)
                finally:
                    self.shortening_depth = depth
            case adaptations.Unbreakable() | adaptations.KeepWithNext() | adaptations.Budgeted():
                if self.policy.budget_ladder and isinstance(node, adaptations.Budgeted) and node.characters is not None:
                    self.combinations = max(self.combinations, node.characters.preferred)
                return self._visit_wrapper(node)
            case (
                sem.Fields()
                | sem.Media()
                | sem.Figure()
                | sem.Table()
                | sem.Action()
                | sem.Link()
                | sem.ActionRow()
                | TextPresentation()
            ):
                return node
            case _ if sem.is_semantic_leaf(node):
                if self.shortening_depth and isinstance(
                    node, sem.Paragraph | sem.Heading | sem.Note | sem.Code | sem.Quote
                ):
                    length = len(Text(node.content).document(self.localization).plain())
                    self.text_choices += min(self.policy.text_ladder, length)
                    self.combinations = max(self.combinations, self.text_choices)
                return node
            case sem.Actions():
                self.combinations = max(self.combinations, len(node.items) * 16)
                return node
            case NativeNode() if self.native is None and (fallback := NativeTraits.of(node).fallback) is not None:
                self.visit(fallback)
                return node
            case NativeNode() if (group := node.semantics.alternatives(node)) is not None:
                self.variant_index += 1
                # Conditional trees charge assignment copying and independent sibling probes.
                self.combinations = max(self.combinations, 8 * self.variant_index * self.variant_index)
                key = NativeTraits.of(node).key
                return self.visit(replace(group, key=Position("variants", self.variant_index) if key is None else key))
            case Alternatives():
                # Canonical content describes identity; it need not render on this target.
                semantic_graph(node.content)
                choices = []
                limitations = []
                for choice in node.choices:
                    if missing := choice.requires - self.capabilities:
                        limitations.append("missing capabilities: " + ", ".join(sorted(missing)))
                        continue
                    try:
                        child = self.visit(choice.node)
                        choices.append(choice if child is choice.node else replace(choice, node=child))
                    except UnsupportedSemanticError as error:
                        limitations.append(error.kind)
                if not choices:
                    msg = "no checked presentation supports this target: " + "; ".join(dict.fromkeys(limitations))
                    raise UnsupportedSemanticError(msg)
                if len(choices) == len(node.choices) and all(
                    a is b for a, b in zip(choices, node.choices, strict=True)
                ):
                    return node
                return replace(node, choices=tuple(choices))
            case _:
                if self.native is not None and (prepared := self.native.visit(node)) is not None:
                    return prepared
                raise UnsupportedSemanticError(type(node).__name__)


def prepare_composition[BodyT: scene.Body, RenderTargetT, AdapterT](
    document: Document[RenderTargetT], request: PlanRequest[BodyT, RenderTargetT, AdapterT]
) -> PreparedComposition[RenderTargetT]:
    policy = request.target.dialect.input_policy(request.target.limits)
    if not policy.inspect:
        return PreparedComposition(document)
    preparation = InputPreparation(policy, request.localization, request.target.capabilities, request.target.extensions)
    try:
        children = tuple(map(preparation.visit, document.children))
        if document.key is not None and request.nav is not None:
            children = (RootRegion[RenderTargetT](children, key=document.key, title=""),)
        elif all(new is old for new, old in zip(children, document.children, strict=True)):
            return PreparedComposition(document, combinations=preparation.combinations)
        return PreparedComposition(replace(document, children=children), combinations=preparation.combinations)
    except UnsupportedSemanticError as error:
        return PreparedComposition(document, limitation=error.kind)
