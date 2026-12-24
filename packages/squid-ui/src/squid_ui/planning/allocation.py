"""Immutable page families, independent of mounted cursor and delivery state.

An allocation stores one presentation and partition per logical region. Its
visible page combinations include nested regions only where their parent page
contains them. Cursor changes select certified output without rerunning search
or changing a sibling.
"""

from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, Protocol
from urllib.parse import quote
from uuid import uuid4

from squid_ui.authoring.adaptations import Paged
from squid_ui.authoring.presentations import SemanticRef
from squid_ui.authoring.semantic import Choices, ChoiceWindow, List, Paginated
from squid_ui.errors import LayoutInvariantError
from squid_ui.interactions.ownership import Controlled
from squid_ui.layout import ElementRef
from squid_ui.pages import FIRST_PAGE, Continuation, InitialPage, PageOwnership, RoutedPage
from squid_ui.planning.composition import (
    CandidateComposition,
    OccurrenceId,
    Placement,
    PlanningContext,
    RegionContract,
)
from squid_ui.planning.fragments import FragmentTree, combined_sources, slice_fragment
from squid_ui.planning.interaction_semantics import ItemSummary
from squid_ui.planning.pagination.cursors import MaterializedCursorRequest
from squid_ui.planning.resources import EMPTY_COST, ResourceCost
from squid_ui.planning.semantic_index import SemanticGraph
from squid_ui.presentation_state import PresentationState

if TYPE_CHECKING:
    from squid_ui.layout import LayoutContext


@dataclass(frozen=True, slots=True)
class RegionAllocation[RenderTargetT, PayloadT]:
    identity: OccurrenceId
    key: str
    cuts: tuple[int, ...]
    pages: tuple[CandidateComposition[RenderTargetT, PayloadT], ...]
    anchors: tuple[frozenset[SemanticRef], ...]
    contract: RegionContract[RenderTargetT, PayloadT]
    allocation: ResourceCost = EMPTY_COST
    source_order: tuple[SemanticRef, ...] = ()

    @property
    def tie_break(self) -> tuple[int, ...]:
        """Prefer, among equivalent allocations, the one with more on its earliest differing page."""
        return tuple(-end for end in self.cuts)

    @property
    def source_prefix(self) -> tuple[str, ...]:
        return self.pages[0].offer.occurrence.page_source.keys

    @property
    def cursor_key(self) -> str:
        return self.contract.cursor_key or self.contract.key

    @property
    def owner(self) -> PageOwnership:
        return self.contract.owner


@dataclass(frozen=True, slots=True)
class PageFamily[RenderTargetT, PayloadT]:
    root: CandidateComposition[RenderTargetT, PayloadT]
    regions: Mapping[OccurrenceId, RegionAllocation[RenderTargetT, PayloadT]]

    def __post_init__(self) -> None:
        object.__setattr__(self, "regions", MappingProxyType(dict(self.regions)))

    @classmethod
    def from_cuts(
        cls,
        root: CandidateComposition[RenderTargetT, PayloadT],
        regions: tuple[FragmentTree[RenderTargetT, PayloadT], ...],
        cuts: tuple[tuple[int, ...], ...],
        context: PlanningContext,
    ) -> PageFamily[RenderTargetT, PayloadT]:
        """Build source fragments from legal cuts; contextual chrome is resolved per view."""
        allocated: dict[OccurrenceId, RegionAllocation[RenderTargetT, PayloadT]] = {}
        for node, ends in zip(regions, cuts, strict=True):
            context.work.consume()
            offer = node.candidate.offer
            assert offer.region is not None
            if ends != tuple(sorted(set(ends))) or not ends or ends[-1] != len(node.units):
                message = "region cuts must cover every unit exactly once"
                raise LayoutInvariantError(message)
            nested: list[tuple[frozenset[SemanticRef], SemanticRef]] = []
            pending = list(node.children)
            while pending:
                child = pending.pop()
                child_offer = child.candidate.offer
                if child_offer.region is not None:
                    nested.append((child_offer.occurrence.sources, child_offer.occurrence.page_source))
                else:
                    pending.extend(child.children)
            anchor_units: Sequence[frozenset[SemanticRef]] = node.units
            if nested:
                anchored: dict[frozenset[SemanticRef], frozenset[SemanticRef]] = {}
                for unit in set(node.units):
                    sources = set(unit)
                    for covered, reference in nested:
                        if covered and covered <= sources:
                            sources.difference_update(covered)
                            sources.add(reference)
                    anchored[unit] = frozenset(sources)
                anchor_units = [anchored[unit] for unit in node.units]
            if offer.fragments is not None and offer.fragments.anchors and offer.occurrence.origin is None:
                anchor_units = [frozenset({target}) for target in offer.fragments.anchors]
            pages: list[CandidateComposition[RenderTargetT, PayloadT]] = []
            anchors: list[frozenset[SemanticRef]] = []
            start = 0
            for end in ends:
                context.work.consume()
                fragment = slice_fragment(node, start, end, context)
                pages.append(fragment)
                anchors.append(combined_sources(anchor_units[start:end]))
                start = end
            sources = combined_sources(anchor_units)
            ordered = tuple(ref for ref in root.offer.occurrence.graph.units if ref in sources)
            allocated[offer.occurrence.identity] = RegionAllocation(
                offer.occurrence.identity,
                offer.region.key,
                ends,
                tuple(pages),
                tuple(anchors),
                offer.region,
                source_order=ordered,
            )
        return cls(root, allocated)

    def contextualize(
        self,
        part: CandidateComposition[RenderTargetT, PayloadT],
        layout: LayoutContext,
        context: PlanningContext,
    ) -> CandidateComposition[RenderTargetT, PayloadT]:
        context.work.consume()
        children = tuple(self.contextualize(child, layout, context) for child in part.children)
        coverage = part.offer.occurrence.fragment
        if coverage is not None and coverage.logical in self.regions:
            chrome = self.regions[coverage.logical].contract.chrome
            scoped = layout._evaluating(context.work.consume, containing=coverage.logical)
            output = chrome.content.evaluate(scoped)
            generated = chrome.realize(output, context)
            children = (
                *(child for child in children if child.offer.occurrence.placement != Placement.FOOTER),
                *generated,
                *(child for child in children if child.offer.occurrence.placement == Placement.FOOTER),
            )
        elif all(child is original for child, original in zip(children, part.children, strict=True)):
            return part
        return CandidateComposition(
            replace(part.offer, children=tuple(child.offer.occurrence for child in children)), children
        )

    def combinations(
        self, context: PlanningContext, selected: Mapping[OccurrenceId, int] | None = None
    ) -> Iterator[tuple[tuple[tuple[OccurrenceId, int], ...], CandidateComposition[RenderTargetT, PayloadT]]]:
        def visit(
            part: CandidateComposition[RenderTargetT, PayloadT],
        ) -> Iterator[tuple[tuple[tuple[OccurrenceId, int], ...], CandidateComposition[RenderTargetT, PayloadT]]]:
            context.work.consume()
            if part.offer.region is not None:
                occurrence = part.offer.occurrence
                identity = occurrence.fragment.logical if occurrence.fragment is not None else occurrence.identity
                region = self.regions[identity]
                index = min(max(0, selected.get(identity, 0)), len(region.pages) - 1) if selected is not None else 0
                pages = enumerate(region.pages) if selected is None else ((index, region.pages[index]),)
                for index, page in pages:
                    context.work.consume()
                    for coordinates, visible in visit(page):
                        yield ((identity, index), *coordinates), visible
                return

            if not part.children:
                yield (), part
                return

            # Enumerate the sibling product lazily. Only nesting consumes Python stack.
            cursors = [visit(part.children[0])]
            path: list[tuple[tuple[tuple[OccurrenceId, int], ...], CandidateComposition[RenderTargetT, PayloadT]]] = []
            while cursors:
                context.work.consume()
                choice = next(cursors[-1], None)
                if choice is None:
                    cursors.pop()
                    if path:
                        path.pop()
                    continue
                path.append(choice)
                if len(path) < len(part.children):
                    cursors.append(visit(part.children[len(path)]))
                    continue
                context.work.consume(len(path))
                children = tuple(child for _, child in path)
                yield (
                    tuple(position for positions, _ in path for position in positions),
                    part
                    if all(child is original for child, original in zip(children, part.children, strict=True))
                    else CandidateComposition(
                        replace(part.offer, children=tuple(child.offer.occurrence for child in children)), children
                    ),
                )
                path.pop()

        if not self.regions:
            context.work.consume()
            yield (), self.root
            return
        yield from visit(self.root)


@dataclass(frozen=True, slots=True)
class CertifiedPage[OutputT]:
    coordinates: tuple[tuple[OccurrenceId, int], ...]
    output: OutputT


@dataclass(frozen=True, slots=True)
class RegionPages:
    """A certified region's cuts and the sources each page shows, without its search graph."""

    key: str
    cuts: tuple[int, ...]
    anchors: tuple[frozenset[SemanticRef], ...]
    allocation: ResourceCost
    source_order: tuple[SemanticRef, ...] = ()
    owner: PageOwnership = FIRST_PAGE
    cursor_key: str = ""
    source_prefix: tuple[str, ...] = ()

    def content(self, graph: SemanticGraph[Any, Any]) -> object | None:
        """The authored content whose change makes a remembered page stale, if the region owns any.

        The document fingerprint stands in for regions that return None.
        """
        authored = graph.units.get(SemanticRef(self.source_prefix))
        if authored is None:
            return None
        if isinstance(authored.value, Paginated | Paged | List):
            return replace(authored.value, page=FIRST_PAGE)
        if isinstance(authored.value, ChoiceWindow):
            # Picking a result changes the remaining selection limit, not the result order.
            return tuple(choice.key for choice in authored.value.children[-1].choices)
        if isinstance(authored.value, Choices):
            # A press changes the selection, which must not move the reader to another page.
            return (authored.value.key, authored.value.choices, authored.value.rows)
        return None

    def cursor(
        self, graph: SemanticGraph[Any, Any], presentation: PresentationState, fingerprint: str
    ) -> MaterializedCursorRequest:
        """Describe this region's cursor against the current authored graph.

        Anchors are keyed by source path relative to the region; an item summary
        anchors as its item. Ownership comes from the current authored value, and an
        initial-page element reference resolves to the anchor of the page showing it.
        """

        def keyed(ref: SemanticRef) -> bool:
            unit = graph.units.get(ref)
            return not ref.keys[-1].startswith("@") or (unit is not None and isinstance(unit.value, ItemSummary))

        def anchor(ref: tuple[str, ...]) -> str:
            unit = graph.units.get(SemanticRef(ref))
            if unit is not None and isinstance(unit.value, ItemSummary):
                ref = ref[:-1]
            return "/".join(quote(part, safe="") for part in ref[len(self.source_prefix) :])

        anchors: dict[str, int] = {}
        for page, sources in enumerate(self.anchors):
            for source in sources:
                if keyed(source):
                    anchors.setdefault(anchor(source.keys), page)
        order = tuple(anchor(ref.keys) for ref in self.source_order if keyed(ref))
        authored = graph.units.get(SemanticRef(self.source_prefix))
        owner = (
            authored.value.page
            if authored is not None and isinstance(authored.value, Paginated | Paged | List)
            else self.owner
        )
        if (
            owner == FIRST_PAGE
            and authored is not None
            and isinstance(authored.value, ChoiceWindow)
            and (initial := authored.value.initial) is not None
        ):
            # Plain menus anchor options directly. Paired menus anchor the list
            # rows, whose keys match their options even under a wrapper.
            target = next((ref for page in self.anchors for ref in page if ref.keys[-1] == initial), None)
            if target is not None:
                owner = InitialPage(anchor=anchor(target.keys))
        if not isinstance(owner, Controlled | RoutedPage):
            stored = presentation.cursor(self.cursor_key)
            if stored.fingerprint == fingerprint and 0 <= stored.position.page < len(self.cuts):
                covered = {anchor(ref.keys) for ref in self.anchors[stored.position.page]}
                if stored.position.anchor is not None and stored.position.anchor in covered:
                    anchors[stored.position.anchor] = stored.position.page
        if isinstance(owner, Continuation):
            owner = replace(owner, anchor="")
        elif isinstance(owner, InitialPage) and isinstance(owner.anchor, ElementRef):
            reference = owner.anchor
            matches = [
                ref
                for ref, unit in graph.units.items()
                if ref.keys[: len(self.source_prefix)] == self.source_prefix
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
                        for page, sources in enumerate(self.anchors)
                        if any(source.keys[: len(prefix)] == prefix for source in sources)
                    ),
                    None,
                )
                if first_page is not None:
                    anchors[resolved] = first_page
            owner = replace(owner, anchor=resolved)
        return MaterializedCursorRequest(self.cursor_key, len(self.cuts), fingerprint, anchors, owner, order)


class AllocationSelection[OutputT](Protocol):
    @property
    def identity(self) -> str: ...

    @property
    def regions(self) -> Mapping[OccurrenceId, RegionPages]: ...

    def select(self, coordinates: Mapping[OccurrenceId, int] | None = None) -> OutputT: ...

    def visible(self, coordinates: Mapping[OccurrenceId, int]) -> Mapping[OccurrenceId, int]: ...


def _index_pages[OutputT](
    pages: tuple[CertifiedPage[OutputT], ...],
) -> Mapping[tuple[OccurrenceId, ...], Mapping[tuple[int, ...], CertifiedPage[OutputT]]]:
    index: dict[tuple[OccurrenceId, ...], dict[tuple[int, ...], CertifiedPage[OutputT]]] = {}
    for page in pages:
        identities = tuple(identity for identity, _ in page.coordinates)
        positions = tuple(position for _, position in page.coordinates)
        index.setdefault(identities, {})[positions] = page
    return MappingProxyType({key: MappingProxyType(value) for key, value in index.items()})


def _select_page[OutputT](
    index: Mapping[tuple[OccurrenceId, ...], Mapping[tuple[int, ...], CertifiedPage[OutputT]]],
    regions: Mapping[OccurrenceId, RegionPages],
    coordinates: Mapping[OccurrenceId, int] | None,
) -> CertifiedPage[OutputT]:
    positions = coordinates or {}
    if positions.keys() - regions.keys():
        message = "page coordinates contain an unknown region occurrence"
        raise LayoutInvariantError(message)
    # Nested pages have different visible-region sets. Index each set separately
    # so sibling Cartesian products do not make every cursor turn a linear scan.
    for identities, pages in index.items():
        key = tuple(max(0, min(positions.get(identity, 0), len(regions[identity].cuts) - 1)) for identity in identities)
        if page := pages.get(key):
            return page
    message = "certified allocation lost a reachable page combination"
    raise LayoutInvariantError(message)


@dataclass(frozen=True, slots=True)
class AllocationSnapshot[OutputT]:
    """Certified outputs and navigation metadata without the search's authored graph.

    Output conversion preserves coordinates and allocation identity. It must not
    change layout or resource costs; this operation does not recertify the pages.
    Outputs and region owners may still contain live bindings, so snapshots remain
    owner-local unless their producer explicitly removes those references.
    """

    identity: str
    regions: Mapping[OccurrenceId, RegionPages]
    pages: tuple[CertifiedPage[OutputT], ...]
    selection: tuple[tuple[OccurrenceId, str], ...] = ()
    assemble_view: Callable[[Mapping[OccurrenceId, int]], OutputT] | None = field(
        default=None, kw_only=True, repr=False, compare=False
    )
    _page_index: Mapping[tuple[OccurrenceId, ...], Mapping[tuple[int, ...], CertifiedPage[OutputT]]] = field(
        init=False, repr=False, compare=False
    )

    def __post_init__(self) -> None:
        object.__setattr__(self, "regions", MappingProxyType(dict(self.regions)))
        object.__setattr__(self, "_page_index", _index_pages(self.pages))

    @classmethod
    def certify[RenderTargetT, PayloadT](
        cls,
        family: PageFamily[RenderTargetT, PayloadT],
        pages: tuple[CertifiedPage[OutputT], ...],
        selection: tuple[tuple[OccurrenceId, str], ...],
        *,
        assemble_view: Callable[[Mapping[OccurrenceId, int]], OutputT] | None = None,
    ) -> AllocationSnapshot[OutputT]:
        """Capture a certified family's metadata without retaining its search graph."""
        contracts = {}
        pending = [family.root]
        while pending:
            part = pending.pop()
            if part.offer.region is not None:
                contracts[part.offer.occurrence.identity] = part.offer.region
            pending.extend(part.children)
        regions = {
            identity: RegionPages(
                region.key,
                region.cuts,
                region.anchors,
                region.allocation,
                region.source_order,
                contracts[identity].owner,
                contracts[identity].cursor_key or region.key,
                region.pages[0].offer.occurrence.page_source.keys,
            )
            for identity, region in family.regions.items()
        }
        return cls(uuid4().hex, regions, pages, selection, assemble_view=assemble_view)

    @classmethod
    def project[SourceT](
        cls,
        source: AllocationSnapshot[SourceT],
        convert: Callable[[SourceT], OutputT],
        *,
        regions: Mapping[OccurrenceId, RegionPages] | None = None,
    ) -> AllocationSnapshot[OutputT]:
        return cls(
            source.identity,
            source.regions if regions is None else regions,
            tuple(CertifiedPage(page.coordinates, convert(page.output)) for page in source.pages),
            source.selection,
        )

    def visible(self, coordinates: Mapping[OccurrenceId, int]) -> Mapping[OccurrenceId, int]:
        if self.assemble_view is not None:
            if coordinates.keys() - self.regions.keys():
                message = "page coordinates contain an unknown region occurrence"
                raise LayoutInvariantError(message)
            return {
                identity: max(0, min(coordinates.get(identity, 0), len(region.cuts) - 1))
                for identity, region in self.regions.items()
            }
        return dict(_select_page(self._page_index, self.regions, coordinates).coordinates)

    def select(self, coordinates: Mapping[OccurrenceId, int] | None = None) -> OutputT:
        if self.assemble_view is not None:
            return self.assemble_view(self.visible(coordinates or {}))
        return _select_page(self._page_index, self.regions, coordinates).output
