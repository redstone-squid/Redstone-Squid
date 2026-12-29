"""Resolve pure contextual content against one captured, bounded layout attempt."""

from dataclasses import dataclass, replace
from typing import Any, Protocol

from squid_ui import scene
from squid_ui.authoring.semantic import Boundary, Contextual, Document, DocumentLike, Group, LayoutNode, PreparedSlot
from squid_ui.authoring.traversal import map_layout_children, namespace_keys
from squid_ui.content.text import NEUTRAL, Localization
from squid_ui.errors import LayoutError
from squid_ui.layout import (
    DocumentScope,
    ElementLookup,
    FactUnavailableError,
    PlannedElement,
)
from squid_ui.planning.composition import CertificateScope, OccurrenceId, WorkBudget
from squid_ui.planning.errors import CompositionInfeasibleError, CompositionSearchExhaustedError
from squid_ui.planning.identity import stable_fingerprint
from squid_ui.planning.request import CompositionOptions
from squid_ui.planning.result import PlanEvent, PlanResult
from squid_ui.planning.rules import lower_rules
from squid_ui.planning.semantic_capture import ScopeReader, SemanticCapture
from squid_ui.planning.semantic_index import semantic_graph
from squid_ui.presentation_state import RetainedCompositionUpdate
from squid_ui.selectors import Match

CONTEXT_PHASES = 4
"""How many attempts can each use a full share of the work limit."""


class PlanAttempts[R, BodyT: scene.Body](Protocol):
    def attempt(
        self,
        document: Document[R],
        options: CompositionOptions,
        scope: CertificateScope,
        work: WorkBudget,
        *,
        phase: int | None = None,
    ) -> PlanResult[BodyT]:
        """Certify a family of pages, or only the demanded view when no family fits."""
        ...

    def moves_pages(self, document: Document[R], result: PlanResult[BodyT]) -> bool:
        """Whether the open page no longer starts where the delivered page before it ended."""
        ...


class ContextResolutionError(LayoutError):
    """A contextual attempt failed without publishing any candidate output."""

    def __init__(self, reason: str, keys: tuple[str, ...], rounds: int) -> None:
        self.reason = reason
        self.keys = keys
        self.rounds = rounds
        super().__init__(f"contextual layout {reason} after {rounds} rounds: {', '.join(keys)}")


@dataclass(frozen=True, slots=True)
class _AuthoredLookup:
    """Find elements as the author wrote them, including those missing from the current attempt."""

    authored: SemanticCapture
    reader: ElementLookup
    owner: str | None = None
    namespace: str | None = None

    def __call__(self, target: tuple[str, ...] | Match[Any]) -> PlannedElement | None:
        if isinstance(target, Match):
            if target._token is not self.authored.index._token:
                return self.reader(target)
            keys = self.authored.references[self.authored.index.index(target)].keys
            return self.reader(keys) or PlannedElement(keys)
        if self.owner is not None:
            if (reference := self.authored.element(target, owner=self.owner)) is not None:
                return self.reader(reference.keys) or PlannedElement(reference.keys)
            if self.namespace is not None:
                generated = self.reader((*target[:-1], f"{self.namespace}.{target[-1]}"))
                if generated is not None:
                    return generated
        return self.reader(target)


class ContextualResolution[R, BodyT: scene.Body]:
    """Keep working content and query evidence private to one planning attempt."""

    def __init__(
        self, document: Document[R], *, work_limit: int, max_rounds: int = 16, localization: Localization = NEUTRAL
    ) -> None:
        self.work = WorkBudget(work_limit)
        self.localization = localization
        self.max_rounds = max_rounds
        self.blocks: dict[str, Contextual[R, Any]] = {}
        self.working: dict[str, tuple[LayoutNode[R, Any], ...]] = {}
        self.assets = document.assets
        self.generated_assets: dict[str, tuple[Any, ...]] = {}
        self.view_dependent = False
        self.excluded: list[tuple[tuple[OccurrenceId, str], ...]] = []
        self.last_choices: tuple[tuple[OccurrenceId, str], ...] = ()
        self.rejected: list[ContextResolutionError] = []

        def declare(node: LayoutNode[R, Any], path: str) -> tuple[LayoutNode[R, Any], ...]:
            self.work.consume()
            if isinstance(node, Contextual):
                node = replace(node, _identity=path)
                node = map_layout_children(node, path, declare)
                assert isinstance(node, Contextual)
                self.blocks[path] = node
                self.working[path] = namespace_keys(node.children, node.key or path)
                return (node,)
            return (map_layout_children(node, path, declare),)

        self.document = replace(
            document,
            children=tuple(child for i, node in enumerate(document.children) for child in declare(node, f"root.{i}")),
        )

        def authored(node: LayoutNode[R, Any], path: str) -> tuple[LayoutNode[R, Any], ...]:
            if isinstance(node, Contextual):
                node = replace(node, children=(*node.children, *node._prepared), _prepared=())
            return (map_layout_children(node, path, authored),)

        authored_nodes = tuple(
            child for i, node in enumerate(self.document.children) for child in authored(node, str(i))
        )
        graph = semantic_graph(Group(authored_nodes, key=document.key or "@document"), consume=self.work.consume)
        capture = SemanticCapture(graph, self.work.consume, localization)
        self.authored_capture = capture
        self.authored = DocumentScope(ScopeReader(capture, frozenset(capture.references)), len(capture.references))

    def _document(self, *, logical: bool = False) -> Document[R]:
        def expand(node: LayoutNode[R, Any], path: str) -> tuple[LayoutNode[R, Any], ...]:
            self.work.consume()
            if isinstance(node, Contextual):
                return (
                    replace(
                        node,
                        children=tuple(
                            child
                            for i, value in enumerate(self.working[node._identity])
                            for child in expand(value, f"{path}.{i}")
                        ),
                        components=self.blocks[node._identity].components if logical else (),
                        _prepared=self.blocks[node._identity]._prepared if logical else (),
                    ),
                )
            return (map_layout_children(node, path, expand),)

        return replace(
            self.document,
            children=tuple(
                child for i, node in enumerate(self.document.children) for child in expand(node, f"root.{i}")
            ),
            assets=(*self.assets, *(asset for values in self.generated_assets.values() for asset in values)),
        )

    def _output(self, block: Contextual[R, Any], value: DocumentLike[R, Any]) -> tuple[LayoutNode[R, Any], ...]:
        document, _ = lower_rules(Document.of(value), self.localization, scope=f"{block._identity}:")
        if document.key is not None:
            message = f"context {block.key}: generated content cannot replace the document identity"
            raise LayoutError(message)
        self.generated_assets[block._identity] = document.assets
        slots = {
            (id(slot.component), slot.key): prepared
            for slot, prepared in zip(block.components, block._prepared, strict=True)
        }

        def substitute(node: LayoutNode[R, Any], path: str) -> tuple[LayoutNode[R, Any], ...]:
            self.work.consume()
            if isinstance(node, Boundary):
                prepared = slots.get((id(node.component), node.key))
                if prepared is None:
                    message = f"context {block.key}: component {node.key!r} was not declared in components"
                    raise LayoutError(message)
                placement = node.key if block._scope == "$" else f"{block._scope}.{node.key}"
                return (PreparedSlot(prepared.children, key=node.key, placement=placement),)
            if isinstance(node, Contextual):
                message = f"context {block.key}: declare nested contextual content before planning"
                raise LayoutError(message)
            return (map_layout_children(node, path, substitute),)

        nodes = tuple(child for i, node in enumerate(document.children) for child in substitute(node, str(i)))
        return namespace_keys(nodes, block.key or block._identity)

    def solve(
        self, planner: PlanAttempts[R, BodyT], options: CompositionOptions, scope: CertificateScope
    ) -> PlanResult[BodyT]:
        """Plan attempts until contextual content converges, excluding choices that never do.

        Oscillation or non-convergence under family certification retries with view
        certification. A failure after that excludes the last attempt's offer choices,
        if any, and starts over from the authored content.
        """
        self.certificate_scope = scope
        initial = dict(self.working)
        while True:
            try:
                return self._solve(planner, options)
            except ContextResolutionError as error:
                if self.certificate_scope is not CertificateScope.VIEW and error.reason in (
                    "oscillates",
                    "did not converge",
                ):
                    self.certificate_scope = CertificateScope.VIEW
                    continue
                if not self.last_choices or self.last_choices in self.excluded:
                    raise
                self.rejected.append(error)
                self.excluded.append(self.last_choices)
                self.working = dict(initial)
                self.generated_assets.clear()
                self.certificate_scope = scope
                self.view_dependent = False
            except (CompositionInfeasibleError, CompositionSearchExhaustedError) as error:
                if not self.rejected:
                    raise
                reason = "has no convergent declared alternative"
                raise ContextResolutionError(reason, self.rejected[-1].keys, self.rejected[-1].rounds) from error

    def _solve(self, planner: PlanAttempts[R, BodyT], options: CompositionOptions) -> PlanResult[BodyT]:
        options = replace(options, excluded=(*options.excluded, *self.excluded))
        seen: set[str] = set()
        previous: str | None = None
        observations: list[tuple[object, object]] = []
        changed: list[str] = []
        for round_number in range(1, self.max_rounds + 1):
            self.work.consume()
            query_document = self._document(logical=True)
            result = planner.attempt(
                self._document(),
                options,
                self.certificate_scope,
                self.work,
                phase=max(1, self.work.limit // CONTEXT_PHASES),
            )
            # A closed-family failure does not disprove the demanded view, so the attempt may certify only it.
            self.certificate_scope = result.certificate
            self.last_choices = result._choices
            layout = result.layout
            if layout is None:
                message = "contextual content needs an automatic semantic composition target"
                raise LayoutError(message)
            pending: list[str] = []
            unresolved_offscreen = False
            changed = []
            observations = []
            for identity, containing, required in layout._invocations:
                self.work.consume()
                block = self.blocks[identity]
                ctx = layout._evaluating(
                    self.work.consume,
                    owner=block._scope,
                    containing=containing,
                    partial=self.certificate_scope is CertificateScope.VIEW,
                    authored=self.authored,
                )
                ctx._find = _AuthoredLookup(self.authored_capture, ctx._find, block._scope, block.key)
                try:
                    output = block.evaluate(ctx)
                    old_assets = self.generated_assets.get(identity, ())
                    nodes = self._output(block, output)
                    if stable_fingerprint(old_assets, consume=self.work.consume) != stable_fingerprint(
                        self.generated_assets.get(identity, ()), consume=self.work.consume
                    ):
                        changed.append(block.key or identity)
                except FactUnavailableError:
                    if required:
                        pending.append(block.key or identity)
                    else:
                        unresolved_offscreen = True
                    continue
                self.view_dependent |= ctx.view_dependent
                observations.extend(ctx.observations)
                before = stable_fingerprint(self.working[identity], consume=self.work.consume)
                after = stable_fingerprint(nodes, consume=self.work.consume)
                self.working[identity] = nodes
                if after != before:
                    changed.append(block.key or identity)
            if (
                self.view_dependent
                and self.certificate_scope is CertificateScope.FAMILY
                and planner.moves_pages(self._document(), result)
            ):
                # These page breaks assume that every page has this page's content. Start from where
                # the page before it ended instead, so that no item is skipped or repeated.
                self.certificate_scope = CertificateScope.ONWARD
                seen.clear()
                previous = None
                continue
            signature = stable_fingerprint(
                (self.working, self.certificate_scope, observations, result.report.regions),
                consume=self.work.consume,
            )
            if not changed:
                if unresolved_offscreen and self.certificate_scope is not CertificateScope.VIEW:
                    self.certificate_scope = CertificateScope.VIEW
                    seen.clear()
                    continue
                if pending:
                    reason = "has unresolved required facts"
                    raise ContextResolutionError(reason, tuple(pending), round_number)
            if not changed and signature == previous:
                # The input handlers were generated from the same observed facts.
                # Re-running search here could choose different cuts under the
                # remaining budget and invalidate those captured handler values.
                assert result.layout is not None
                final_layout = result.layout._evaluating(
                    None, partial=self.certificate_scope is CertificateScope.VIEW, authored=self.authored
                )
                final_layout._find = _AuthoredLookup(self.authored_capture, final_layout._find)
                return replace(
                    result,
                    layout=final_layout,
                    query_document=query_document,
                    report=replace(
                        result.report,
                        events=(
                            *result.report.events,
                            *(
                                PlanEvent("context.rejected", ", ".join(failure.keys), failure.reason)
                                for failure in self.rejected
                            ),
                        ),
                    ),
                    certificate=CertificateScope.VIEW
                    if self.certificate_scope is CertificateScope.VIEW or self.view_dependent
                    else CertificateScope.FAMILY,
                    session_updates=tuple(
                        update for update in result.session_updates if not isinstance(update, RetainedCompositionUpdate)
                    ),
                    metrics=replace(result.metrics, work_used=self.work.spent, context_rounds=round_number),
                )
            if signature in seen and signature != previous:
                reason = "oscillates"
                raise ContextResolutionError(reason, self._unstable(changed), round_number)
            seen.add(signature)
            previous = signature
        reason = "did not converge"
        raise ContextResolutionError(reason, self._unstable(changed), self.max_rounds)

    def _unstable(self, changed: list[str]) -> tuple[str, ...]:
        """Name the content that kept changing, or all of it if only the facts it read did."""
        return tuple(dict.fromkeys(changed)) or tuple(block.key or identity for identity, block in self.blocks.items())
