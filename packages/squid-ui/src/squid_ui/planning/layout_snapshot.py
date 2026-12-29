"""Capture canonical source occurrences and page-fragment provenance during planning."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from functools import cached_property
from types import MappingProxyType
from typing import Any, Literal

from squid_ui._fingerprints import content_fingerprint
from squid_ui.authoring.adaptations import OptionalContent
from squid_ui.authoring.presentations import (
    Alternatives,
    FidelityEffect,
    Omission,
    Replacement,
    SemanticRef,
    Shortening,
)
from squid_ui.authoring.semantic import Choices, Contextual, FallbackContent, List
from squid_ui.layout import (
    DocumentScope,
    ElementTarget,
    Known,
    LayoutContext,
    PageCoordinate,
    PlannedElement,
    RegionFacts,
    RegionRef,
    Unknown,
    UnknownReason,
    partial_lookup,
)
from squid_ui.pages import PagePosition
from squid_ui.paths import sort_key
from squid_ui.planning.allocation import PageFamily
from squid_ui.planning.composition import (
    CandidateComposition,
    CertificateScope,
    OccurrenceId,
    Placement,
    PlanningContext,
)
from squid_ui.planning.pagination.materialized import materialized_navigation
from squid_ui.planning.realizations import SelectRealization
from squid_ui.planning.semantic_capture import ScopeReader, SemanticCapture
from squid_ui.planning.semantic_index import SemanticGraph, semantic_graph
from squid_ui.selectors import Query, Selector

type _Pages = tuple[tuple[OccurrenceId, int], ...]
"""The page of each pager around some content, outermost first."""


@dataclass(frozen=True, slots=True)
class _Decisions:
    """What the chosen offers say about the document as a whole."""

    shown: frozenset[SemanticRef]
    forms: Mapping[SemanticRef, int | str]
    effects: tuple[FidelityEffect, ...]


@dataclass(frozen=True, slots=True)
class _ElementReader:
    capture: SemanticCapture
    decisions: _Decisions
    fragments: Mapping[SemanticRef, tuple[_Pages, ...]]
    selected: Mapping[OccurrenceId, int]
    regions: Mapping[RegionRef, RegionFacts]
    consume: Callable[[int], None] | None

    def __call__(self, target: ElementTarget | SemanticRef) -> PlannedElement | None:
        if self.consume is not None:
            self.consume(len(self.capture.references) + len(self.fragments) + len(self.decisions.effects))
        reference = target if isinstance(target, SemanticRef) else self.capture.element(target)
        if reference is None or not self.capture.has(reference):
            return None
        keys = reference.keys

        def within(source: SemanticRef) -> bool:
            return source.keys[: len(keys)] == keys

        chains = [pages for source, found in self.fragments.items() if within(source) for pages in found]
        effects = tuple(
            effect
            for effect in self.decisions.effects
            if within(effect.source) or keys[: len(effect.source.keys)] == effect.source.keys
        )
        return PlannedElement(
            keys,
            any(map(within, self.decisions.shown)),
            any(all(self.selected.get(pager) == page for pager, page in pages) for pages in chains),
            self.decisions.forms.get(reference, 0),
            any(isinstance(effect, Shortening | Omission | Replacement) for effect in effects),
            effects,
            Known(tuple(sorted({pages[-1][1] + 1 if pages else 1 for pages in chains}))),
            self.regions.get(RegionRef(keys)),
        )


@dataclass
class _FamilyView:
    layout: FamilyLayout
    coordinates: Mapping[OccurrenceId, int]

    @cached_property
    def context(self) -> LayoutContext:
        return self.layout.snapshot.context(
            self.coordinates,
            complete=self.layout.context.certificate_scope is not CertificateScope.VIEW,
            consume=self.layout.context.work.consume,
        )

    def find(self, target: ElementTarget | SemanticRef) -> PlannedElement | None:
        return self.context._find(target)


@dataclass(frozen=True, slots=True)
class _FamilyScope:
    view: _FamilyView
    name: Literal["authored", "placed", "visible"]

    def __call__[T](self, selector: Selector[T]) -> Query[T]:
        scope: DocumentScope = getattr(self.view.context, self.name)
        return scope.query(selector)


def _represented(part: CandidateComposition[Any, Any], graph: SemanticGraph[Any, Any]) -> set[SemanticRef]:
    """The authored content that one chosen offer puts in the message, without what it omits."""
    offer = part.offer
    occurrence = offer.occurrence
    found: set[SemanticRef] = set()
    if occurrence.origin is None:
        if occurrence.reference in graph.units:
            found.add(occurrence.reference)
        # Individual options are addressable without being separate graph units.
        if isinstance(offer.payload, SelectRealization):
            menu = occurrence.reference.keys
            unit = graph.units.get(occurrence.reference)
            choices = unit.value.choices if unit is not None and isinstance(unit.value, Choices) else ()
            keys = {str(choice.key): choice.key for choice in choices}
            found.update(
                SemanticRef((*menu, keys.get(option.value, option.value))) for option in offer.payload.node.options
            )
        if offer.fragments is not None:
            span = occurrence.fragment
            anchors = offer.fragments.anchors
            found.update(anchors if span is None else anchors[span.start : span.end])
    if not part.children or offer.fragments is not None:
        found |= occurrence.sources
    for effect in offer.effects:
        if isinstance(effect, Omission):
            found -= graph.atoms(effect.source)
    return found


class FamilyLayout:
    """Candidate facts, with canonical query capture built only when requested."""

    def __init__(
        self,
        family: PageFamily[Any, Any],
        context: PlanningContext,
        selected: Mapping[OccurrenceId, int] | None = None,
    ) -> None:
        self.family = family
        self.context = context
        self.selected = selected
        self._snapshot: LayoutSnapshot | None = None
        graph = family.root.offer.occurrence.graph
        self.region_refs = {
            identity: RegionRef(region.pages[0].offer.occurrence.page_source.keys)
            for identity, region in family.regions.items()
        }
        self.counts = {
            identity: len(region.pages) if any(region.anchors) else 0 for identity, region in family.regions.items()
        }
        self.groups: dict[OccurrenceId, int | None] = {}
        for identity, ref in self.region_refs.items():
            unit = graph.units.get(SemanticRef(ref.keys))
            self.groups[identity] = (
                unit.value.group_count if unit is not None and isinstance(unit.value, List) else None
            )

    @property
    def snapshot(self) -> LayoutSnapshot:
        if self._snapshot is None:
            self._snapshot = LayoutSnapshot(self.family, self.context, self.selected, facts=self)
        return self._snapshot

    def regions(self, selected: Mapping[OccurrenceId, int], *, complete: bool) -> dict[RegionRef, RegionFacts]:
        result: dict[RegionRef, RegionFacts] = {}
        unknown = Unknown(UnknownReason.INCOMPLETE, "only this view was resolved")
        unknown_index = Unknown(UnknownReason.INCOMPLETE, "preceding rendered pages have not been certified")
        for identity, ref in self.region_refs.items():
            count = Known(self.counts[identity]) if complete else unknown
            selection = (
                PageCoordinate(
                    identity, Known(selected[identity]) if complete or selected[identity] == 0 else unknown_index
                )
                if identity in selected and self.counts[identity] > 0
                else None
            )
            contract = self.family.regions[identity].contract
            navigation = None
            if identity in selected:
                route = (
                    None
                    if self.context.mounted
                    else "composition.page." + content_fingerprint(sort_key(identity.path))[:24]
                )
                navigation = materialized_navigation(
                    contract.cursor_key or contract.key,
                    PagePosition(page=selected[identity]),
                    len(self.family.regions[identity].pages),
                    selection,
                    count,
                    self.context.chrome,
                    self.context.presentation,
                    contract.owner,
                    route_prefix=route,
                )
            groups = self.groups[identity]
            result[ref] = RegionFacts(
                identity,
                count,
                Known(selection),
                Known(groups)
                if groups is not None
                else Unknown(UnknownReason.UNSUPPORTED, "no fixed item grouping was declared"),
                _navigation=navigation,
            )
        return result

    def for_view(self, coordinates: Mapping[OccurrenceId, int]) -> LayoutContext:
        view = _FamilyView(self, coordinates)
        return LayoutContext(
            authored=DocumentScope(_FamilyScope(view, "authored")),
            placed=DocumentScope(_FamilyScope(view, "placed")),
            visible=DocumentScope(_FamilyScope(view, "visible")),
            regions=self.regions(coordinates, complete=self.context.certificate_scope is not CertificateScope.VIEW),
            find=view.find,
            capabilities=self.context.capabilities,
            localization=self.context.localization,
        )


@dataclass(frozen=True, slots=True)
class _CapturedView:
    capture: SemanticCapture
    visible: frozenset[SemanticRef]
    invocations: tuple[tuple[str, OccurrenceId | None, bool], ...]


class LayoutSnapshot:
    """Immutable facts for a materialized family, reusable across its certified views."""

    def __init__[R, P](
        self,
        family: PageFamily[R, P],
        context: PlanningContext,
        selected: Mapping[OccurrenceId, int] | None = None,
        *,
        facts: FamilyLayout | None = None,
    ) -> None:
        graph = family.root.offer.occurrence.graph
        choices: list[tuple[OccurrenceId, str]] = []
        shown: set[SemanticRef] = set()
        forms: dict[SemanticRef, int | str] = {}
        effects: dict[FidelityEffect, None] = {}
        pending = [family.root]
        while pending:
            part = pending.pop()
            occurrence = part.offer.occurrence
            context.work.consume(1 + len(part.offer.effects))
            value = occurrence.graph.units[occurrence.reference].value
            if isinstance(value, Alternatives | FallbackContent | OptionalContent):
                choices.append((occurrence.identity, part.offer.key))
            effects.update(dict.fromkeys(part.offer.effects))
            for reference, form in part.offer.forms:
                origin = occurrence.origin
                forms.update(dict.fromkeys(origin.references(reference) if origin is not None else (reference,), form))
            shown |= _represented(part, graph)
            pending.extend(part.children)
        self.choices = tuple(choices)
        self._decisions = _Decisions(frozenset(shown), MappingProxyType(forms), tuple(effects))
        self.capabilities = context.capabilities
        self.localization = context.localization
        self.facts = facts or FamilyLayout(family, context, selected)
        self.facts._snapshot = self
        self.region_refs = self.facts.region_refs
        self.counts = self.facts.counts
        self._views: dict[frozenset[tuple[OccurrenceId, int]], _CapturedView] = {}
        current_invocations: dict[str, tuple[OccurrenceId | None, bool]] = {}
        base_invocations: dict[str, tuple[OccurrenceId | None, bool]] = {}
        if context.certificate_scope is not CertificateScope.VIEW:
            pending_scopes: list[tuple[CandidateComposition[R, P], OccurrenceId | None]] = [(family.root, None)]
            while pending_scopes:
                part, containing = pending_scopes.pop()
                context.work.consume()
                occurrence = part.offer.occurrence
                if part.offer.region is not None:
                    containing = occurrence.identity
                value = occurrence.graph.units[occurrence.reference].value
                if isinstance(value, Contextual):
                    base_invocations[value._identity] = (containing, False)
                elif isinstance(value, Alternatives):
                    source = semantic_graph(value.content, consume=context.work.consume)
                    for unit in source.units.values():
                        if isinstance(unit.value, Contextual):
                            base_invocations.setdefault(unit.value._identity, (containing, False))
                pending_scopes.extend((child, containing) for child in part.children)
        fragments: dict[SemanticRef, dict[_Pages, None]] = {}

        def visit(
            part: CandidateComposition[R, P],
            coordinates: Mapping[OccurrenceId, int],
            chain: _Pages,
            visible: set[SemanticRef],
        ) -> None:
            context.work.consume()
            occurrence = part.offer.occurrence
            if occurrence.placement == Placement.NAVIGATION:
                return
            if (coverage := occurrence.fragment) is not None and (
                coverage.logical in coordinates and not any(identity == coverage.logical for identity, _ in chain)
            ):
                chain = (*chain, (coverage.logical, coordinates[coverage.logical]))
            value = occurrence.graph.units[occurrence.reference].value
            containing = chain[-1][0] if chain else None
            if isinstance(value, Contextual):
                current_invocations[value._identity] = (containing, True)
            elif isinstance(value, Alternatives):
                source = semantic_graph(value.content, consume=context.work.consume)
                for unit in source.units.values():
                    if isinstance(unit.value, Contextual):
                        current_invocations.setdefault(unit.value._identity, (containing, False))
            for source in _represented(part, graph):
                context.work.consume()
                fragments.setdefault(source, {})[chain] = None
                if source in graph.units:
                    visible.add(source)
            for child in part.children:
                visit(child, coordinates, chain, visible)

        for coordinates, visible in family.combinations(context, selected):
            represented: set[SemanticRef] = set()
            current_invocations.clear()
            current_invocations.update(base_invocations)
            visit(visible, dict(coordinates), (), represented)
            for source in tuple(represented):
                unit = graph.units.get(source)
                while unit is not None and unit.parent is not None:
                    context.work.consume()
                    represented.add(unit.parent)
                    unit = graph.units[unit.parent]
            self._views[frozenset(coordinates)] = _CapturedView(
                SemanticCapture(graph, context.work.consume, context.localization),
                frozenset(represented),
                tuple(
                    (identity, containing, required) for identity, (containing, required) in current_invocations.items()
                ),
            )
        # Correspondence can represent a canonical container without retaining
        # that container's target node. Derive only its missing ancestor facts.
        own_references = frozenset(fragments)
        for source, source_fragments in tuple(fragments.items()):
            unit = graph.units.get(source)
            while unit is not None and unit.parent is not None:
                context.work.consume()
                if unit.parent not in own_references:
                    fragments.setdefault(unit.parent, {}).update(source_fragments)
                unit = graph.units[unit.parent]
        self.placed = frozenset(ref for ref in fragments if ref in graph.units)
        self.fragments = MappingProxyType({ref: tuple(values) for ref, values in fragments.items()})

    def context(
        self,
        coordinates: Mapping[OccurrenceId, int],
        *,
        containing: OccurrenceId | None = None,
        consume: Callable[[int], None] | None = None,
        complete: bool = True,
    ) -> LayoutContext:
        selected = coordinates
        view = self._views.get(frozenset(selected.items()))
        if view is None:
            message = "layout capture needs one reachable coordinate combination"
            raise ValueError(message)
        regions = self.facts.regions(selected, complete=complete)
        capture = view.capture
        find = _ElementReader(capture, self._decisions, self.fragments, selected, regions, consume)
        return LayoutContext(
            authored=DocumentScope(
                ScopeReader(capture, frozenset(capture.references), consume), len(capture.references)
            ),
            placed=DocumentScope(ScopeReader(capture, self.placed, consume), len(capture.references)),
            visible=DocumentScope(ScopeReader(capture, view.visible, consume), len(capture.references)),
            regions=MappingProxyType(regions),
            find=find if complete else partial_lookup(find),
            containing=containing,
            capabilities=self.capabilities,
            localization=self.localization,
            invocations=view.invocations,
        )
