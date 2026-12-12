"""Capture canonical source occurrences and page-fragment provenance during planning."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from functools import cached_property
from types import MappingProxyType
from typing import Any, Literal

from squid_ui._fingerprints import content_fingerprint
from squid_ui.authoring.adaptations import OptionalContent
from squid_ui.authoring.presentations import Alternatives, Omission, SemanticRef
from squid_ui.authoring.semantic import Contextual, FallbackContent, List
from squid_ui.layout import (
    DocumentScope,
    ElementRef,
    FragmentLocation,
    Known,
    LayoutContext,
    Locations,
    PageAddress,
    PageCoordinate,
    RegionFacts,
    RegionRef,
    Unknown,
    UnknownReason,
)
from squid_ui.pages import PagePosition
from squid_ui.planning.allocation import PageFamily
from squid_ui.planning.composition import (
    CandidateComposition,
    CertificateScope,
    OccurrenceId,
    Placement,
    PlanningContext,
)
from squid_ui.planning.pagination.materialized import materialized_navigation
from squid_ui.planning.semantic_capture import ScopeReader, SemanticCapture
from squid_ui.planning.semantic_index import semantic_graph
from squid_ui.selectors import Match, Query, Selector


@dataclass(frozen=True, slots=True)
class _Fragment:
    source: SemanticRef
    page: tuple[tuple[OccurrenceId, int], ...]
    span: tuple[int, int] | None
    repeated: bool


@dataclass(frozen=True, slots=True)
class _LocationReader:
    capture: SemanticCapture
    locations: Mapping[SemanticRef, tuple[FragmentLocation, ...]]
    regions: Mapping[RegionRef, RegionFacts]
    complete: bool
    consume: Callable[[int], None] | None

    def __call__[T](self, target: ElementRef[T] | Match[T], within: RegionRef | None) -> Locations:
        if self.consume is not None:
            self.consume(len(self.capture.references))
        if isinstance(target, Match):
            reference = self.capture.references[self.capture.index.index(target)]
        else:
            candidates = self.capture.elements(target, within=within)
            if len(candidates) > 1:
                message = f"ambiguous element reference: {target.keys!r}"
                raise ValueError(message)
            if not candidates:
                return Locations((), self.complete)
            reference = candidates[0]
        locations = self.locations.get(reference, ())
        if within is not None:
            identity = self.regions[within].identity
            locations = tuple(
                loc for loc in locations if any(coord.region == identity for coord in loc.page.coordinates)
            )
        return Locations(locations, self.complete)


@dataclass
class _FamilyView:
    layout: FamilyLayout
    coordinates: Mapping[OccurrenceId, int]

    @cached_property
    def context(self) -> LayoutContext:
        return self.layout.snapshot.context(
            self.coordinates,
            complete=self.layout.context.certificate_scope is CertificateScope.FAMILY,
            consume=self.layout.context.work.consume,
        )

    def locate[T](self, target: ElementRef[T] | Match[T], within: RegionRef | None) -> Locations:
        return self.context.locate(target, within=within)


@dataclass(frozen=True, slots=True)
class _FamilyScope:
    view: _FamilyView
    name: Literal["authored", "placed", "visible"]

    def __call__[T](self, selector: Selector[T]) -> Query[T]:
        scope: DocumentScope = getattr(self.view.context, self.name)
        return scope.query(selector)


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
                route = None if self.context.mounted else "composition.page." + content_fingerprint(identity.path)[:24]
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
            regions=self.regions(coordinates, complete=self.context.certificate_scope is CertificateScope.FAMILY),
            locate=view.locate,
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
        pending = [family.root]
        while pending:
            part = pending.pop()
            occurrence = part.offer.occurrence
            value = occurrence.graph.units[occurrence.reference].value
            if isinstance(value, Alternatives | FallbackContent | OptionalContent):
                choices.append((occurrence.identity, part.offer.key))
            pending.extend(part.children)
        self.choices = tuple(choices)
        self.capabilities = context.capabilities
        self.localization = context.localization
        self.facts = facts or FamilyLayout(family, context, selected)
        self.facts._snapshot = self
        self.region_refs = self.facts.region_refs
        self.counts = self.facts.counts
        self._views: dict[frozenset[tuple[OccurrenceId, int]], _CapturedView] = {}
        current_invocations: dict[str, tuple[OccurrenceId | None, bool]] = {}
        base_invocations: dict[str, tuple[OccurrenceId | None, bool]] = {}
        if context.certificate_scope is CertificateScope.FAMILY:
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
        fragments: dict[SemanticRef, dict[_Fragment, None]] = {}
        anchors: dict[SemanticRef, dict[_Fragment, None]] = {}

        def add(source: SemanticRef, fragment: _Fragment) -> None:
            if source in graph.units:
                fragments.setdefault(source, {})[replace(fragment, source=source)] = None

        def visit(
            part: CandidateComposition[R, P],
            coordinates: Mapping[OccurrenceId, int],
            chain: tuple[tuple[OccurrenceId, int], ...],
            repeated: frozenset[SemanticRef],
            span: tuple[int, int] | None,
            visible: set[SemanticRef],
        ) -> None:
            context.work.consume()
            occurrence = part.offer.occurrence
            if occurrence.placement == Placement.NAVIGATION:
                return
            if (coverage := occurrence.fragment) is not None:
                span = (coverage.start, coverage.end)
                repeated |= coverage.repeated
                if coverage.logical in coordinates and not any(identity == coverage.logical for identity, _ in chain):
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
            reference = occurrence.reference
            fragment = _Fragment(reference, chain, span, reference in repeated)
            # Individual options are addressable without being separate graph units.
            if occurrence.origin is None and coverage is not None and (contract := part.offer.fragments) is not None:
                for anchor in contract.anchors[coverage.start : coverage.end]:
                    context.work.consume()
                    anchors.setdefault(anchor, {})[replace(fragment, source=anchor)] = None
            omitted: set[SemanticRef] = set()
            for effect in part.offer.effects:
                if isinstance(effect, Omission):
                    omitted.update(graph.atoms(effect.source))
            if occurrence.origin is None and reference in graph.units and reference not in omitted:
                visible.add(reference)
                add(reference, fragment)
            if not part.children or part.offer.fragments is not None:
                for source in occurrence.sources - omitted:
                    context.work.consume()
                    visible.add(source)
                    add(source, replace(fragment, repeated=source in repeated))
            for child in part.children:
                visit(child, coordinates, chain, repeated, span, visible)

        for coordinates, visible in family.combinations(context, selected):
            represented: set[SemanticRef] = set()
            current_invocations.clear()
            current_invocations.update(base_invocations)
            visit(visible, dict(coordinates), (), frozenset(), None, represented)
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
            parent = graph.units[source].parent
            while parent is not None:
                context.work.consume()
                if parent not in own_references:
                    for fragment in source_fragments:
                        add(parent, fragment)
                parent = graph.units[parent].parent
        self.placed = frozenset(fragments)
        fragments.update(anchors)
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
        unknown_index = Unknown(UnknownReason.INCOMPLETE, "preceding rendered pages have not been certified")
        regions = self.facts.regions(selected, complete=complete)
        locations: dict[SemanticRef, tuple[FragmentLocation, ...]] = {}
        for source, fragments in self.fragments.items():
            locations[source] = tuple(
                FragmentLocation(
                    OccurrenceId(source.keys),
                    PageAddress(
                        tuple(
                            PageCoordinate(
                                identity,
                                Known(index) if complete or index == 0 else unknown_index,
                            )
                            for identity, index in fragment.page
                        )
                    ),
                    ordinal,
                    fragment.repeated,
                    all(selected.get(identity) == index for identity, index in fragment.page),
                )
                for ordinal, fragment in enumerate(fragments)
                if complete or all(selected.get(identity) == index for identity, index in fragment.page)
            )
        capture = view.capture
        return LayoutContext(
            authored=DocumentScope(
                ScopeReader(capture, frozenset(capture.references), consume), len(capture.references)
            ),
            placed=DocumentScope(ScopeReader(capture, self.placed, consume), len(capture.references)),
            visible=DocumentScope(ScopeReader(capture, view.visible, consume), len(capture.references)),
            regions=MappingProxyType(regions),
            locate=_LocationReader(capture, MappingProxyType(locations), regions, complete, consume),
            containing=containing,
            capabilities=self.capabilities,
            localization=self.localization,
            invocations=view.invocations,
        )
