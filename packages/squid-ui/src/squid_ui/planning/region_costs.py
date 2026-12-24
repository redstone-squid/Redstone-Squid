"""Measure one region's pages without repeating the other regions' choices.

A message with several pagers has one view for every combination of their pages. When
the target promises that regions add up, a page costs the same in all of those views,
so certification and page search measure it once, beside a small page of every other region.
"""

from collections.abc import Mapping
from dataclasses import dataclass, replace
from typing import Any

from squid_ui.authoring.adaptations import Budgeted
from squid_ui.layout import FactUnavailableError
from squid_ui.planning.allocation import PageFamily
from squid_ui.planning.composition import (
    CandidateComposition,
    CandidateViolation,
    OccurrenceId,
    PlanningContext,
    SeparateRegionRules,
)
from squid_ui.planning.fragments import FragmentTree, slice_fragment
from squid_ui.planning.layout_snapshot import FamilyLayout
from squid_ui.planning.page_checks import measure_view
from squid_ui.planning.resources import EMPTY_COST, ResourceCost
from squid_ui.planning.semantic_correspondence import budget_floor


@dataclass(frozen=True, slots=True)
class RegionPageCost:
    """What one page adds to every view that shows it."""

    cost: ResourceCost
    body: ResourceCost
    """The part spent by the region's own content, excluding navigation."""
    shortfall: int
    controls: frozenset[str]
    """The binding and form keys visible on the page."""


class SharedPageError(Exception):
    """A page uses a shared resource, so its cost depends on the rest of the message."""


class RegionCosts[RenderTargetT, PayloadT]:
    """Page costs for one assignment of forms. Use `of`, which checks that they add up.

    Only the first pages are measured in advance. Measuring a later one can still raise SharedPageError.
    """

    def __init__(
        self,
        root: CandidateComposition[RenderTargetT, PayloadT],
        regions: Mapping[OccurrenceId, FragmentTree[RenderTargetT, PayloadT]],
        rules: SeparateRegionRules[RenderTargetT, PayloadT, Any, Any, Any],
        context: PlanningContext,
    ) -> None:
        self.root = root
        self.regions = regions
        self.rules = rules
        self.context = context
        self.fixed = EMPTY_COST
        """The cost of everything outside the regions."""
        nodes = tuple(regions.values())
        self._whole = PageFamily.from_cuts(root, nodes, tuple((len(node.units),) for node in nodes), context)
        self._reference = PageFamily(
            root,
            {
                identity: replace(region, pages=(slice_fragment(regions[identity], 0, self._first(identity), context),))
                for identity, region in self._whole.regions.items()
            },
        )
        self._pages: dict[
            tuple[OccurrenceId, int, int, int | None, int], RegionPageCost | tuple[CandidateViolation, ...]
        ] = {}

    def _first(self, identity: OccurrenceId) -> int:
        return self.regions[identity].legal_ends[0]

    @classmethod
    def of(
        cls,
        root: CandidateComposition[RenderTargetT, PayloadT],
        regions: Mapping[OccurrenceId, FragmentTree[RenderTargetT, PayloadT]],
        rules: object,
        context: PlanningContext,
    ) -> RegionCosts[RenderTargetT, PayloadT] | None:
        """Return the costs, or None when a page could cost more or less beside other pages."""
        if not isinstance(rules, SeparateRegionRules) or not all(node.legal_ends for node in regions.values()):
            return None
        pending = [(root, False)]
        while pending:
            context.work.consume()
            part, in_region = pending.pop()
            offer = part.offer
            occurrence = offer.occurrence
            value = occurrence.graph.units[occurrence.reference].value
            # A budget can span several regions, or reserve room that its page does not use.
            if isinstance(value, Budgeted) and (
                part.has_regions
                or (
                    value.characters is not None
                    and budget_floor(occurrence.graph, occurrence.reference, occurrence.ancestors()) > 0
                )
            ):
                return None
            if offer.region is not None:
                if in_region or not offer.region.chrome.counts_only:
                    return None
                in_region = True
            elif part.has_regions and not rules.separates_regions(offer.payload):
                return None
            pending.extend((child, in_region) for child in part.children)
        costs = cls(root, regions, rules, context)
        return costs if costs._measure_fixed() else None

    def _measure_fixed(self) -> bool:
        layout = FamilyLayout(self._reference, self.context)
        selected = dict.fromkeys(self.regions, 0)
        ((_, visible),) = self._reference.combinations(self.context, selected)
        try:
            visible = self._reference.contextualize(visible, layout.for_view(selected), self.context)
        except FactUnavailableError:
            return False
        measured = measure_view(visible, self._reference, self.regions, self.rules, self.context)
        if isinstance(measured, tuple):
            return False
        cost = dict(measured.evaluation.cost.values)
        for region in self._reference.regions.values():
            identity = region.pages[0].offer.occurrence.identity
            page = measured.evaluation.scoped_costs.get(identity)
            # A resource shared with another part is charged once, so its cost depends on both.
            if page is None or measured.evaluation.scoped_resources.get(identity):
                return False
            for axis, used in page.values.items():
                cost[axis] = cost.get(axis, 0) - used
        self.fixed = ResourceCost(cost)
        return True

    def content(self, identity: OccurrenceId, start: int, end: int) -> ResourceCost | None:
        """Measure a page without its navigation, or return None if no page can hold these units."""
        measured = self._measure(identity, start, end, None, 1)
        return measured.cost if isinstance(measured, RegionPageCost) else None

    def page(
        self, identity: OccurrenceId, start: int, end: int, page: int, count: int
    ) -> RegionPageCost | tuple[CandidateViolation, ...]:
        """Measure units `start` to `end` as page `page` of `count`, with its navigation.

        Return the violations of any limit other than the message's own capacities.
        """
        return self._measure(identity, start, end, page, count)

    def _measure(
        self, identity: OccurrenceId, start: int, end: int, page: int | None, count: int
    ) -> RegionPageCost | tuple[CandidateViolation, ...]:
        key = (identity, start, end, page, count)
        if (known := self._pages.get(key)) is not None:
            return known
        fragment = slice_fragment(self.regions[identity], start, end, self.context)
        region = self._whole.regions[identity]
        # Only the measured page is visible; the others just have to exist.
        region = replace(region, pages=(fragment,) * count, anchors=region.anchors * count)
        family = PageFamily(self.root, {**self._reference.regions, identity: region})
        selected = {**dict.fromkeys(self.regions, 0), identity: page or 0}
        ((_, visible),) = family.combinations(self.context, selected)
        if page is not None:
            visible = family.contextualize(visible, FamilyLayout(family, self.context).for_view(selected), self.context)
        measured = measure_view(visible, family, self.regions, self.rules, self.context)
        if isinstance(measured, tuple):
            self._pages[key] = measured
            return measured
        occurrence = fragment.offer.occurrence.identity
        if measured.evaluation.scoped_resources.get(occurrence):
            raise SharedPageError
        result = self._pages[key] = RegionPageCost(
            measured.evaluation.scoped_costs[occurrence],
            measured.costs[identity],
            measured.break_shortfalls[identity, end],
            _controls(visible, occurrence),
        )
        return result


def _controls[R, P](visible: CandidateComposition[R, P], identity: OccurrenceId) -> frozenset[str]:
    keys: set[str] = set()
    pending = [(visible, False)]
    while pending:
        part, inside = pending.pop()
        inside = inside or part.offer.occurrence.identity == identity
        if inside:
            keys.update(control.key for control in (part.offer.binding, part.offer.form) if control is not None)
        pending.extend((child, inside) for child in part.children)
    return frozenset(keys)
