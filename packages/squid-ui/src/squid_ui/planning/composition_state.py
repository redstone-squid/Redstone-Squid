"""Reconcile certified pages with their owners, staging the displayed state for delivery."""

from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from functools import partial
from typing import Any

from squid_ui import scene
from squid_ui.authoring.adaptations import Paged
from squid_ui.authoring.semantic import (
    Choices,
    Contextual,
    Details,
    Document,
    Group,
    Items,
    LayoutNode,
    List,
    Navigation,
    Paginated,
)
from squid_ui.authoring.traversal import map_layout_children
from squid_ui.errors import LayoutInvariantError
from squid_ui.interactions.ownership import Controlled
from squid_ui.layout import Known, RegionRef
from squid_ui.pages import Continuation, PagePosition, RoutedPage
from squid_ui.planning.action_projection import BoundAllocation, ControlTable
from squid_ui.planning.allocation import RegionPages
from squid_ui.planning.composition import CertificateScope, OccurrenceId, SemanticOccurrence
from squid_ui.planning.identity import stable_fingerprint
from squid_ui.planning.offers import cursor_key
from squid_ui.planning.pagination.cursors import CursorCoordinator, MaterializedCursorRequest
from squid_ui.planning.pagination.reuse import AllocationMatch
from squid_ui.planning.request import CompositionOptions, PlanRequest
from squid_ui.planning.result import PlanMetrics, PlanReport, PlanResult, PlanReuse, RegionReport
from squid_ui.planning.reveals import PendingReveals
from squid_ui.planning.semantic_index import ItemBranch, SemanticGraph
from squid_ui.planning.structure import disclosure_state, opened_item
from squid_ui.presentation_state import (
    ActivePagers,
    FormsUpdate,
    NodeValue,
    PartDelivered,
    PresentationState,
    RegionAllocation,
    RegionLayoutState,
    RegionLayoutUpdate,
    RetainedCompositionUpdate,
)


def pages_fingerprint(document: Document[Any], request: PlanRequest[Any, Any, Any]) -> str:
    """Identify what a document's pages divide, leaving out contextual content, which can differ between pages."""

    def strip(node: LayoutNode[Any, Any], path: str) -> tuple[LayoutNode[Any, Any], ...]:
        if isinstance(node, Contextual):
            return (Group((), key=node.key),)
        return (map_layout_children(node, path, strip),)

    children = tuple(child for index, node in enumerate(document.children) for child in strip(node, str(index)))
    return stable_fingerprint((replace(document, children=children, assets=()),), cache=request.fingerprints)


@dataclass(frozen=True, slots=True)
class RetainedComposition[BodyT: scene.Body = Any, RenderTargetT = Any, AdapterT = Any]:
    """One certified allocation and the authored structure needed to present its pages.

    The request retains the live presentation session so page callbacks resolve current
    cursors. Graph and fingerprint describe the authored snapshot, not that mutable state.
    Delivery installs this owner on the session; failed delivery leaves the old owner intact.
    A different document needs its own graph and fingerprint.
    """

    document: Document[RenderTargetT]
    request: PlanRequest[BodyT, RenderTargetT, AdapterT]
    environment: tuple[object, ...]
    options: CompositionOptions
    allocation: BoundAllocation[BodyT] = field(repr=False)
    report: PlanReport
    metrics: PlanMetrics
    graph: SemanticGraph[RenderTargetT, Any] = field(repr=False, compare=False)
    fingerprint: str
    node_values: Mapping[str, NodeValue] = field(repr=False, compare=False)
    """What the reader had opened or navigated to when the allocation was certified."""
    _cursor_fingerprints: dict[OccurrenceId, str] = field(default_factory=dict, repr=False, compare=False)

    @classmethod
    def prepare(
        cls,
        document: Document[RenderTargetT],
        request: PlanRequest[BodyT, RenderTargetT, AdapterT],
        options: CompositionOptions,
        allocation: BoundAllocation[BodyT],
        report: PlanReport,
        metrics: PlanMetrics,
        graph: SemanticGraph[RenderTargetT, Any],
        fingerprint: str,
    ) -> RetainedComposition[BodyT, RenderTargetT, AdapterT]:
        """Capture allocation inputs, excluding the transient page coordinates."""
        return cls(
            document,
            request,
            request.allocation_key(),
            replace(options, pages={}),
            allocation,
            report,
            metrics,
            graph,
            fingerprint,
            dict(request.presentation.node_values),
        )

    def try_reuse(
        self,
        document: Document[RenderTargetT],
        request: PlanRequest[BodyT, RenderTargetT, AdapterT],
        options: CompositionOptions,
    ) -> PlanResult[BodyT] | None:
        """Reuse only when each changed callback has a slot on the certified allocation."""
        if (
            request.allocation_key() != self.environment
            or not isinstance(getattr(request.nav, "version", 0), int)
            or request.presentation is not self.request.presentation
            or request.presentation.node_values != self.node_values
            or replace(options, pages={}) != self.options
        ):
            return None
        match = AllocationMatch.compare(self.document, document)
        if match is None:
            return None
        owner = self
        if match.moved or match.rebind:
            allocation = self.allocation
            if match.rebind and request.custom_rules is not None:
                return None
            graph = SemanticGraph.of(document)
            if match.rebind:
                controls = ControlTable.of(graph)
                if not match.rebind.issubset(map(id, controls.by_key.values())):
                    return None
                allocation = allocation.rebind(controls, request)
            fingerprint = pages_fingerprint(document, request) if allocation.regions else ""
            owner = self.prepare(document, request, options, allocation, self.report, self.metrics, graph, fingerprint)
        return owner.present(options.pages, request=request, options=options)

    def _cursor_fingerprint(self, identity: OccurrenceId, region: RegionPages) -> str:
        """Fingerprint a region's content and cuts once per retained snapshot.

        Page coordinates and delivery state do not affect the cursor's content identity.
        """
        fingerprint = self._cursor_fingerprints.get(identity)
        if fingerprint is None:
            content = region.content(self.graph)
            fingerprint = (
                stable_fingerprint((content, region.cuts), cache=self.request.fingerprints)
                if content is not None
                else self.fingerprint
            )
            self._cursor_fingerprints[identity] = fingerprint
        return fingerprint

    def _hidden_cursors(self, presentation: PresentationState) -> set[str]:
        """Delivered cursors of regions a closed disclosure or unopened item hides.

        Hidden pagers receive no new position or allocation until the reader opens them,
        but keep their remembered position. Every item detail cursor is kept likewise.
        """
        kept: set[str] = set()
        for reference, unit in self.graph.units.items():
            if not isinstance(unit.value, Paginated | Paged | List | Navigation | Choices | Items):
                continue
            occurrence = SemanticOccurrence(OccurrenceId(reference.keys), self.graph, reference)
            if isinstance(unit.value, Items):
                kept.update(
                    key
                    for key in (
                        cursor_key(occurrence),
                        *(cursor_key(occurrence, item=item.key) for item in unit.value.items),
                    )
                    if key in presentation.cursors
                )
                continue
            parent = unit.parent
            hidden = False
            while parent is not None and not hidden:
                ancestor = self.graph.units[parent]
                hidden = (
                    isinstance(ancestor.value, Details)
                    and not disclosure_state(ancestor.value, ancestor.name.id(), presentation)
                ) or (
                    isinstance(ancestor.value, ItemBranch)
                    and ancestor.parent is not None
                    and opened_item(ancestor.value.items, self.graph.units[ancestor.parent].name.id(), presentation)
                    != ancestor.value.item.key
                )
                parent = ancestor.parent
            if hidden and (key := cursor_key(occurrence)) in presentation.cursors:
                kept.add(key)
        return kept

    def present(
        self,
        pages: Mapping[OccurrenceId, int] | None = None,
        *,
        request: PlanRequest[BodyT, RenderTargetT, AdapterT] | None = None,
        options: CompositionOptions | None = None,
    ) -> PlanResult[BodyT]:
        """Select certified output against current cursors without rebuilding authored structure."""
        request = self.request if request is None else request
        options = self.options if options is None else options
        metrics = self.metrics
        if pages is not None:
            options = replace(options, pages=pages)
            metrics = PlanMetrics(cache_hit=True, reuse=PlanReuse.ALLOCATION)
        allocation = self.allocation
        reveals = PendingReveals.resolve(self.graph, request.presentation, allocation.regions)
        desired = reveals.pages
        coordinator = CursorCoordinator(request.presentation, request.positions or {})
        if options.pages.keys() - allocation.regions.keys():
            msg = "page coordinates contain an unknown region occurrence"
            raise LayoutInvariantError(msg)
        cursors: dict[OccurrenceId, tuple[MaterializedCursorRequest, PagePosition]] = {}
        seen: set[str] = set()
        for identity, region in allocation.regions.items():
            if region.cursor_key in seen:
                msg = f"duplicate pager key {region.cursor_key!r}"
                raise LayoutInvariantError(msg)
            seen.add(region.cursor_key)
            cursor = region.cursor(self.graph, request.presentation, self._cursor_fingerprint(identity, region))
            position = coordinator.grant(cursor, page=options.pages.get(identity), reveal=desired.get(identity))
            cursors[identity] = cursor, position
        coordinates = {identity: position.page for identity, (_, position) in cursors.items()}
        visible = allocation.visible(coordinates)
        selected = allocation.select(coordinates)
        reports: list[RegionReport] = []
        retained: set[str] = set()
        for identity, region in allocation.regions.items():
            cursor, position = cursors[identity]
            anchor = cursor.anchor_on(position)
            reports.append(
                RegionReport(
                    identity, region.cursor_key, region.allocation, len(region.cuts), position.page, anchor, region.cuts
                )
            )
            if identity in visible:
                count = (
                    selected.layout._regions[RegionRef(region.source_prefix)].page_count
                    if selected.layout is not None
                    else Known(len(region.cuts))
                )
                coordinator.record(cursor, position, anchor=anchor, count=count)
            elif not isinstance(cursor.owner, Controlled | RoutedPage):
                retained.add(region.cursor_key)
        output = selected.scene
        pagers = coordinator.pagers
        if output.pagers != pagers:
            output = replace(output, pagers=pagers)
        updates = [*coordinator.updates[:-1], reveals.consumed(visible)]
        for identity in visible:
            cursor, position = cursors[identity]
            if isinstance(cursor.owner, Continuation):
                cuts = allocation.regions[identity].cuts
                first = cuts[position.page - 1] if position.page else 0
                sequence = max(
                    (result.request.sequence for result in reveals.resolutions if identity in result.coordinates),
                    default=0,
                )
                updates.append(PartDelivered(cursor.owner.displayed, position.page, len(cuts), first, sequence))
        active = coordinator.updates[-1]
        assert isinstance(active, ActivePagers)
        retained.update(self._hidden_cursors(request.presentation))
        updates.append(ActivePagers(active.keys | retained))
        layout = RegionLayoutState(
            (self.fingerprint,),
            tuple(
                RegionAllocation(
                    region.cursor_key,
                    tuple((str(axis), value) for axis, value in region.allocation.values.items()),
                    tuple(end - start for start, end in zip((0, *region.cuts[:-1]), region.cuts, strict=True)),
                )
                for region in allocation.regions.values()
            ),
        )
        updates.extend((RegionLayoutUpdate(layout), FormsUpdate(dict(self.report.selected_offers))))
        if request.certificate_scope is CertificateScope.FAMILY:
            updates.append(RetainedCompositionUpdate(self))

        return replace(
            selected,
            _select_page=partial(self.present, request=request, options=options),
            scene=output,
            report=replace(
                selected.report,
                search=self.report.search,
                selected_offers=self.report.selected_offers,
                regions=tuple(reports),
            ),
            metrics=metrics,
            session_updates=tuple(updates) if request.session is not None or request.mounted else (),
        )
