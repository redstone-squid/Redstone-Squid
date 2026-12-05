"""Reconcile certified pages with their owners, staging the displayed state for delivery."""

from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from functools import partial
from hashlib import sha256
from typing import Any
from urllib.parse import quote

from squid_ui import scene
from squid_ui.authoring.adaptations import Paged
from squid_ui.authoring.document import Document
from squid_ui.authoring.presentations import SemanticRef
from squid_ui.authoring.semantic import Choices, Details, Group, Items, List, Navigation, Paginated
from squid_ui.errors import LayoutInvariantError
from squid_ui.interactions.ownership import Controlled
from squid_ui.layout import ElementRef, Known, RegionRef
from squid_ui.native import NativeTraits, NativeValue
from squid_ui.overflow import FIRST_PAGE, RoutedPage
from squid_ui.pages import InitialPage, PagePosition
from squid_ui.planning.action_projection import prepare_action_allocation
from squid_ui.planning.allocation import AllocationSelection
from squid_ui.planning.composition import CertificateScope, OccurrenceId, SemanticOccurrence
from squid_ui.planning.identity import requires_live_preparation, stable_fingerprint
from squid_ui.planning.interaction_semantics import ItemSummary
from squid_ui.planning.offers import region_cursor_key
from squid_ui.planning.pagination.cursors import CursorCoordinator, MaterializedCursorRequest
from squid_ui.planning.pagination.reuse import same_allocation_document
from squid_ui.planning.request import CompositionOptions, PlanRequest
from squid_ui.planning.result import PlanMetrics, PlanReport, PlanResult, PlanReuse, RegionReport
from squid_ui.planning.reveals import RevealResolver
from squid_ui.planning.semantic_index import ItemBranch, SemanticGraph, semantic_graph
from squid_ui.planning.structure import disclosure_state, opened_item
from squid_ui.presentation_state import (
    ActivePagers,
    RegionAllocation,
    RegionLayoutState,
    RegionLayoutUpdate,
    RetainedCompositionUpdate,
    RevealsConsumed,
)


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
    allocation: AllocationSelection[PlanResult[BodyT]] = field(repr=False)
    report: PlanReport
    metrics: PlanMetrics
    graph: SemanticGraph[RenderTargetT, Any] = field(repr=False, compare=False)
    fingerprint: str
    _cursor_fingerprints: dict[OccurrenceId, str] = field(default_factory=dict, repr=False, compare=False)

    @classmethod
    def prepare(
        cls,
        document: Document[RenderTargetT],
        request: PlanRequest[BodyT, RenderTargetT, AdapterT],
        options: CompositionOptions,
        allocation: AllocationSelection[PlanResult[BodyT]],
        report: PlanReport,
        metrics: PlanMetrics,
    ) -> RetainedComposition[BodyT, RenderTargetT, AdapterT]:
        """Capture allocation inputs, excluding the transient page coordinates."""
        graph = semantic_graph(Group(document.children, key=document.key or "@document"))
        fingerprint = stable_fingerprint((document,), cache=request.fingerprints)
        if request.session is not None:
            frontend = request.target.adapter.frontend or request.target.adapter.name
            allocation = prepare_action_allocation(allocation, graph, frontend, request.presentation.placements)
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
        )

    def reuse(
        self,
        document: Document[RenderTargetT],
        request: PlanRequest[BodyT, RenderTargetT, AdapterT],
        options: CompositionOptions,
    ) -> PlanResult[BodyT]:
        """Present matching certified cuts with the current authored ownership values."""
        # Controlled coordinates do not invalidate cuts, but their new values must
        # participate in cursor resolution. Unchanged snapshots keep the prepared graph.
        owner = (
            self
            if document == self.document
            else self.prepare(document, request, options, self.allocation, self.report, self.metrics)
        )
        return owner.present(options.pages, request=request, options=options)

    def matches(
        self,
        document: Document[RenderTargetT],
        request: PlanRequest[BodyT, RenderTargetT, AdapterT],
        options: CompositionOptions,
    ) -> bool:
        # Opaque factories may encode changed external state behind the same callable.
        return (
            not requires_live_preparation(document)
            and same_allocation_document(document, self.document)
            and request.allocation_key() == self.environment
            and isinstance(getattr(request.nav, "version", 0), int)
            and request.presentation is self.request.presentation
            and replace(options, pages={}) == self.options
        )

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
        fingerprint = self.fingerprint
        graph = self.graph
        overrides = {**request.presentation.pending_positions, **(request.positions or {})}
        coordinator = CursorCoordinator(request.presentation, overrides=overrides)
        resolutions = (
            RevealResolver(graph).resolve(
                tuple(request.presentation.pending_reveals.values()),
                allocation.regions,
                request.presentation.pending_position_sequence,
            )
            if request.presentation.pending_reveals
            else ()
        )
        desired_reveals = {
            region: page for resolution in resolutions for region, page in resolution.coordinates.items()
        }
        coordinates: dict[OccurrenceId, int] = {}
        requests: dict[OccurrenceId, MaterializedCursorRequest] = {}
        positions: dict[OccurrenceId, PagePosition] = {}
        seen: set[str] = set()
        for identity, region in allocation.regions.items():
            key = region.cursor_key
            if key in seen:
                msg = f"duplicate pager key {key!r}"
                raise LayoutInvariantError(msg)
            seen.add(key)

            def keyed(ref: SemanticRef) -> bool:
                unit = graph.units.get(ref)
                return not ref.keys[-1].startswith("@") or (unit is not None and isinstance(unit.value, ItemSummary))

            def anchor(ref: tuple[str, ...], prefix: tuple[str, ...] = region.source_prefix) -> str:
                unit = graph.units.get(SemanticRef(ref))
                if unit is not None and isinstance(unit.value, ItemSummary):
                    ref = ref[:-1]
                return "/".join(quote(part, safe="") for part in ref[len(prefix) :])

            anchors: dict[str, int] = {}
            for page, sources in enumerate(region.anchors):
                for source in sources:
                    if keyed(source):
                        anchors.setdefault(anchor(source.keys), page)
            order = tuple(anchor(ref.keys) for ref in region.source_order if keyed(ref))
            authored = graph.units.get(SemanticRef(region.source_prefix))
            owner = (
                authored.value.page
                if authored is not None and isinstance(authored.value, Paginated | Paged | List)
                else region.owner
            )
            content = (
                replace(authored.value, page=FIRST_PAGE)
                if authored is not None and isinstance(authored.value, Paginated | Paged | List)
                else None
            )
            if (
                authored is not None
                and isinstance(authored.value, NativeValue)
                and (pagination := NativeTraits.of(authored.value).pagination) is not None
            ):
                owner = pagination.owner
                content = authored.value.semantics.with_pagination(
                    authored.value, replace(pagination, page=0, on_change=None)
                )
            if authored is not None and isinstance(authored.value, Choices):
                # A press changes the selection, which must not move the reader to another page.
                content = (authored.value.key, authored.value.choices, authored.value.rows)
            cursor_fingerprint = self._cursor_fingerprints.get(identity)
            if cursor_fingerprint is None:
                # Content and cuts belong to this retained snapshot; page coordinates
                # and delivery state do not affect the cursor's content identity.
                cursor_fingerprint = (
                    stable_fingerprint((content, region.cuts), cache=request.fingerprints)
                    if content is not None
                    else fingerprint
                )
                self._cursor_fingerprints[identity] = cursor_fingerprint
            if not isinstance(owner, Controlled | RoutedPage):
                stored = request.presentation.cursor(key)
                if stored.fingerprint == cursor_fingerprint and 0 <= stored.position.page < len(region.cuts):
                    covered = {anchor(ref.keys) for ref in region.anchors[stored.position.page]}
                    if stored.position.anchor is not None and stored.position.anchor in covered:
                        anchors[stored.position.anchor] = stored.position.page
            if isinstance(owner, InitialPage) and isinstance(owner.anchor, ElementRef):
                reference = owner.anchor
                matches = [
                    ref
                    for ref, unit in graph.units.items()
                    if ref.keys[: len(region.source_prefix)] == region.source_prefix
                    and isinstance(unit.value, reference.kind)
                    and (
                        ref.keys[-len(reference.keys) :] == reference.keys
                        or (len(reference.keys) == 1 and ref.keys[-1].endswith(f".{reference.keys[0]}"))
                    )
                ]
                if len(matches) > 1:
                    message = f"ambiguous reveal reference: {reference.keys!r}"
                    raise LayoutInvariantError(message)
                resolved = anchor(matches[0].keys) if matches else ""
                if matches:
                    prefix = matches[0].keys
                    first_page = next(
                        (
                            page
                            for page, sources in enumerate(region.anchors)
                            if any(source.keys[: len(prefix)] == prefix for source in sources)
                        ),
                        None,
                    )
                    if first_page is not None:
                        anchors[resolved] = first_page
                owner = replace(owner, anchor=resolved)
            cursor = MaterializedCursorRequest(key, len(region.cuts), cursor_fingerprint, anchors, owner, order)
            position = coordinator.grant(cursor)
            if identity in desired_reveals and key not in (request.positions or {}):
                position = PagePosition(page=desired_reveals[identity])
            if identity in options.pages:
                position = PagePosition(page=max(0, min(options.pages[identity], len(region.cuts) - 1)))
            coordinates[identity] = position.page
            requests[identity] = cursor
            positions[identity] = position
        if options.pages.keys() - allocation.regions.keys():
            msg = "page coordinates contain an unknown region occurrence"
            raise LayoutInvariantError(msg)
        visible = allocation.visible(coordinates)
        selected = allocation.select(coordinates)
        reports: list[RegionReport] = []
        retained: set[str] = set()
        for identity, region in allocation.regions.items():
            cursor = requests[identity]
            position = positions[identity]
            page_anchors = cursor.anchors or {}
            selected_anchor = position.anchor
            if selected_anchor is None or page_anchors.get(selected_anchor) != position.page:
                selected_anchor = next(
                    (key for key in cursor.source_order if page_anchors.get(key) == position.page), None
                )
            reports.append(
                RegionReport(
                    identity,
                    region.cursor_key,
                    region.allocation,
                    len(region.cuts),
                    position.page,
                    selected_anchor,
                    region.cuts,
                )
            )
            if identity in visible:
                count = (
                    selected.layout.region(RegionRef(region.source_prefix)).page_count
                    if selected.layout is not None
                    else Known(len(region.cuts))
                )
                coordinator.record(cursor, position, anchor=selected_anchor, count=count)
            elif not isinstance(cursor.owner, Controlled | RoutedPage):
                retained.add(region.cursor_key)
        output = replace(selected.scene, pagers=coordinator.pagers)
        updates = list(coordinator.updates[:-1])
        updates.append(
            RevealsConsumed(
                tuple(resolution.request for resolution in resolutions if resolution.settled(desired_reveals, visible))
            )
        )
        active = coordinator.updates[-1]
        assert isinstance(active, ActivePagers)
        # A closed disclosure hides its layout scopes without deleting their delivered cursors.
        # Hidden pagers receive no new position or allocation until the reader opens them.
        for reference, unit in graph.units.items():
            if isinstance(unit.value, Items):
                keys = (
                    f"{unit.value.key}.items",
                    *(f"{unit.value.key}.{item.key}.detail" for item in unit.value.items),
                )
                retained.update(key for key in keys if key in request.presentation.cursors)
            if not isinstance(unit.value, Paginated | Paged | List | Navigation | Choices) and not (
                NativeTraits.of(unit.value).pagination is not None
            ):
                continue
            parent = unit.parent
            hidden = nested_region = False
            while parent is not None:
                ancestor = graph.units[parent]
                hidden |= isinstance(ancestor.value, Details) and not disclosure_state(
                    ancestor.value, request.presentation
                )
                if isinstance(ancestor.value, ItemBranch):
                    hidden |= opened_item(ancestor.value.items, request.presentation) != ancestor.value.item.key
                nested_region |= isinstance(ancestor.value, Paginated)
                parent = ancestor.parent
            if hidden:
                if (pagination := NativeTraits.of(unit.value).pagination) is not None:
                    key = pagination.key or region_cursor_key(
                        SemanticOccurrence(OccurrenceId(reference.keys), graph, reference)
                    )
                else:
                    key = (
                        region_cursor_key(SemanticOccurrence(OccurrenceId(reference.keys), graph, reference))
                        if isinstance(unit.value, Paginated) or (isinstance(unit.value, Paged) and nested_region)
                        else f"{unit.value.key}.destinations"
                        if isinstance(unit.value, Navigation)
                        else f"{unit.value.key}.choices"
                        if isinstance(unit.value, Choices)
                        else unit.value.key
                        if isinstance(unit.value, Paged | List)
                        else ""
                    )
                if key in request.presentation.cursors:
                    retained.add(key)
        updates.append(ActivePagers(active.keys | retained))
        layout = RegionLayoutState(
            fingerprint,
            tuple(
                RegionAllocation(
                    region.cursor_key,
                    tuple((str(axis), value) for axis, value in region.allocation.values.items()),
                    tuple(end - start for start, end in zip((0, *region.cuts[:-1]), region.cuts, strict=True)),
                )
                for region in allocation.regions.values()
            ),
        )
        updates.append(RegionLayoutUpdate(layout))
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
                scene_fingerprint=sha256(scene.Codec.dumps(output).encode()).hexdigest(),
            ),
            metrics=metrics,
            session_updates=tuple(updates) if request.session is not None or request.composition is None else (),
        )
