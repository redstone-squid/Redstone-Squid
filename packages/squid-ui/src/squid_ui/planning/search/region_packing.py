"""Choose the pages of several sibling regions together, when their costs add up.

Trying every combination of cuts grows exponentially with the number of units. When a
page costs the same whatever its siblings show, only the space each region gets matters.
Filling every page as far as it goes is then the best use of that space, so the search
runs over ways to share the message instead of over cuts.
"""

from bisect import bisect_right
from collections.abc import Iterator, Mapping
from dataclasses import replace
from functools import cache
from itertools import pairwise
from typing import Any

from squid_ui.planning.allocation import PageFamily
from squid_ui.planning.certification import FamilyCertifier
from squid_ui.planning.composition import CertificateScope, OccurrenceId, PlanningContext, SeparableRegionRules
from squid_ui.planning.fragments import FragmentTree, slice_fragment
from squid_ui.planning.layout_snapshot import FamilyLayout
from squid_ui.planning.page_checks import MeasuredView, measure_view
from squid_ui.planning.search.partitions import PartitionTask
from squid_ui.target_types import Axis

type Usage = tuple[int, ...]
"""Usage on each limited axis, above the view where every region shows only its first unit.

No pages of a region can stay below zero, because one of them holds that first unit.
"""

type Cuts = tuple[int, ...]


class NotSeparableError(Exception):
    """A measurement showed that these regions cannot be packed separately."""


class OnlyShortPagesError(Exception):
    """Every layout that fits has a page with less on it than the author asked for."""


def _add(left: Usage, right: Usage) -> Usage:
    return tuple(a + b for a, b in zip(left, right, strict=True))


def _subtract(left: Usage, right: Usage) -> Usage:
    return tuple(a - b for a, b in zip(left, right, strict=True))


def _peak(left: Usage, right: Usage) -> Usage:
    return tuple(map(max, left, right, strict=True))


def _within(usage: Usage, limit: Usage) -> bool:
    return all(used <= most for used, most in zip(usage, limit, strict=True))


def _undominated(usages: set[Usage], context: PlanningContext) -> tuple[Usage, ...]:
    kept: list[Usage] = []
    for usage in sorted(usages):
        context.work.consume(1 + len(kept))
        if not any(_within(other, usage) for other in kept):
            kept.append(usage)
    return tuple(kept)


class _Region:
    """The ways to cut one region, given how much space its pages may use."""

    def __init__(self, packer: RegionPacker, index: int, node: FragmentTree[Any, Any]) -> None:
        contract = node.candidate.offer.region
        assert contract is not None
        self.packer = packer
        self.index = index
        self.path = node.candidate.offer.occurrence.identity.path
        self.size = len(node.units)
        self.ends = node.legal_ends or (0,)
        # A page size needs no check here, because pages past it break a limit of their own.
        self.required = contract.required_ends
        self.settled = node.settled
        self.max_units = contract.max_units
        self.min_fill = contract.min_fill
        self.widows = contract.widows
        self.allow_short = False
        """Whether to use pages that have less on them than the author asked for."""
        self.left_out_short = False
        """Whether some page was refused only for having too little on it."""
        self.page = cache(self._measure)
        self.known: dict[int, dict[int, Usage | None]] = {}
        """Usage of the pages measured from each start, by the index of their end."""
        self.controls = cache(self._controls)
        self.fits_alone = cache(self._fits_alone)
        self.frontier = cache(self._frontier)

    def _measure(self, start: int, end: int) -> tuple[Usage, int] | None:
        measured = self.packer.measure(self.index, start, end)
        if end:
            index = bisect_right(self.ends, end) - 1
            self.known.setdefault(start, {})[index] = None if measured is None else measured[0]
        return measured

    def _controls(self, page: int, count: int) -> Usage | None:
        return self.packer.controls(self.index, page, count)

    def _fits(self, start: int, end: int, room: Usage) -> bool:
        self.packer.context.work.consume()
        measured = self.page(start, end)
        return measured is not None and _within(measured[0], room)

    def _ends(self, start: int, page: int, count: int, budget: Usage) -> Iterator[int]:
        """Yield the usable ends of a page, fullest first.

        Without a minimum fill, the fullest is the only one that matters: starting the next
        page earlier never helps.
        """
        if page < len(self.settled):
            if page < count - 1:
                yield self.settled[page]
            return
        first = bisect_right(self.ends, start) if self.size else 0
        limit = self.size
        if (boundary := bisect_right(self.required, start)) < len(self.required):
            limit = min(limit, self.required[boundary])
        remaining = count - page - 1
        if page and self.packer.first_pages_only:
            # Turning to this page plans the message again, so it does not have to fit yet.
            last = min(bisect_right(self.ends, limit), len(self.ends) - remaining)
            if last > first and (remaining or limit == self.size):
                yield self.ends[last - 1]
            return
        controls = self.controls(page, count)
        if controls is None:
            return
        room = _subtract(budget, controls)
        if self.max_units is not None:
            limit = min(limit, start + self.max_units)
        if not remaining:
            if limit == self.size and self._fits(start, self.size, room):
                if 0 < self.size - start < self.widows and not self.allow_short:
                    self.left_out_short = True
                else:
                    yield self.size
            return
        # Every later page needs an end of its own.
        last = min(bisect_right(self.ends, limit), len(self.ends) - remaining)
        if last <= first or not self._fits(start, self.ends[first], room):
            return
        low = self._furthest(start, first, last, room)
        # A last page that is too small can take units from the one before it.
        for index in range(low, first - 1, -1):
            measured = self.page(start, self.ends[index])
            assert measured is not None
            if measured[1] < self.min_fill and not self.allow_short:
                self.left_out_short = True
                return
            yield self.ends[index]
            if self.allow_short or (not self.min_fill and self.widows == 1):
                return

    def _furthest(self, start: int, first: int, last: int, room: Usage) -> int:
        """Return the index of the last end before `last` that fits, given that `first` does."""
        low, high = first, last
        self.packer.context.work.consume(len(self.known[start]))
        for index, usage in self.known[start].items():
            if usage is not None and _within(usage, room):
                low = max(low, min(index, last - 1))
            else:
                high = min(high, index)
        even = False
        while high - low > 1:
            # Pages mostly grow evenly, so aim for where the room runs out and step past it.
            # Halving every other time keeps uneven ones from taking long.
            probe = (low + high) // 2 if even else self._aim(start, first, low, high, room)
            even = not even
            if self._fits(start, self.ends[probe], room):
                low = probe
            else:
                high = probe
        return low

    def _aim(self, start: int, first: int, low: int, high: int, room: Usage) -> int:
        known = self.known[start]
        begin, reached = known[first], known[low]
        assert begin is not None
        assert reached is not None
        if low == first:
            return min(low * 2 - first + 8, (low + high) // 2)
        aims = [
            low + (most - now) * (low - first) // (now - before)
            for before, now, most in zip(begin, reached, room, strict=True)
            if now > before
        ]
        return max(low + 1, min(high - 1, min(aims, default=high) + 1))

    def fill(self, budget: Usage, count: int) -> tuple[Cuts, Usage] | None:
        """Cut the region into `count` pages within `budget`, with the most on its earliest pages."""
        cuts: list[int] = []
        failed: set[tuple[int, int]] = set()
        choices = [self._ends(0, 0, count, budget)]
        while choices:
            end = next(choices[-1], None)
            if end is None:
                choices.pop()
                if cuts:
                    failed.add((len(cuts), cuts.pop()))
            elif len(cuts) == count - 1:
                return self._used((*cuts, end))
            elif (len(cuts) + 1, end) not in failed:
                cuts.append(end)
                choices.append(self._ends(end, len(cuts), count, budget))
        return None

    def _fits_alone(self, count: int) -> bool:
        """Whether `count` pages fit when every other region shows only its first unit."""
        return self.fill(self.packer.capacity, count) is not None

    def _used(self, cuts: Cuts) -> tuple[Cuts, Usage]:
        peak = self.packer.zero
        shown = 1 if self.packer.first_pages_only else len(cuts)
        for page, (start, end) in enumerate(pairwise((0, *cuts[:shown]))):
            if page < len(self.settled):
                continue
            measured, controls = self.page(start, end), self.controls(page, len(cuts))
            assert measured is not None
            assert controls is not None
            peak = _peak(peak, _add(measured[0], controls))
        return cuts, peak

    def _frontier(self, count: int) -> tuple[Usage, ...]:
        """The least space that `count` pages can do with, as tradeoffs between the axes."""
        capacity = self.packer.capacity
        return _undominated(set(self._tradeoffs(capacity, count, tuple(range(len(capacity))))), self.packer.context)

    def _tradeoffs(self, budget: Usage, count: int, axes: tuple[int, ...]) -> Iterator[Usage]:
        """Yield the least usage on `axes` within `budget`, for every useful way to favour one axis over another."""
        if self.fill(budget, count) is None:
            return
        least = list(budget)
        for axis in axes:
            least[axis] = self._least(budget, count, axis)
        # Mostly one set of cuts is the tightest on every axis.
        if (filled := self.fill(tuple(least), count)) is not None:
            yield filled[1]
            return
        axis = min(axes, key=lambda axis: budget[axis] - least[axis])
        others = tuple(other for other in axes if other != axis)
        while budget[axis] >= least[axis]:
            found = tuple(self._tradeoffs(budget, count, others))
            yield from found
            budget = (*budget[:axis], max(usage[axis] for usage in found) - 1, *budget[axis + 1 :])

    def _least(self, budget: Usage, count: int, axis: int) -> int:
        """Return the least that `count` pages within `budget` can use on one axis."""
        filled = self.fill(budget, count)
        assert filled is not None
        low, best = 0, filled[1][axis]
        while low < best:
            middle = (low + best) // 2
            if (tighter := self.fill((*budget[:axis], middle, *budget[axis + 1 :]), count)) is None:
                low = middle + 1
            else:
                best = tighter[1][axis]
        return best


class RegionPacker:
    """Find the best partition of one assignment's regions, or prove that it has none.

    Quality within an assignment is the number of page turns, then the layout with more on
    its earliest differing page. Pages that break badly are left out. When only those fit,
    `pack` raises `OnlyShortPagesError`, because it does not weigh one against another.
    """

    def __init__(
        self,
        task: PartitionTask[Any, Any],
        certifier: FamilyCertifier[Any, Any, Any, Any, Any, Any],
        rules: SeparableRegionRules[Any, Any],
    ) -> None:
        # Without a limit on the whole message, the regions have nothing to share.
        if not certifier.context.capacities or not rules.separates_regions(task.candidate):
            raise NotSeparableError
        self.rules = rules
        self.nodes = task.regions
        self.certifier = certifier
        self.context = certifier.context
        self.axes = tuple(sorted(self.context.capacities))
        self.identities = tuple(node.candidate.offer.occurrence.identity for node in self.nodes)
        self.node_by_identity: Mapping[OccurrenceId, FragmentTree[Any, Any]] = dict(
            zip(self.identities, self.nodes, strict=True)
        )
        whole = PageFamily.from_cuts(
            task.candidate, self.nodes, tuple((len(node.units),) for node in self.nodes), self.context
        )
        self.first = PageFamily(
            whole.root,
            {
                identity: replace(
                    whole.regions[identity],
                    pages=(slice_fragment(node, 0, (node.legal_ends or (0,))[0], self.context),),
                )
                for identity, node in zip(self.identities, self.nodes, strict=True)
            },
        )
        self.first_pages_only = self.context.certificate_scope is CertificateScope.VIEW
        """Whether only the first page of each region has to fit."""
        if self.first_pages_only:
            finest = PageFamily.from_cuts(
                task.candidate, self.nodes, tuple(node.legal_ends or (0,) for node in self.nodes), self.context
            )
            if any(self.certifier.shown_pages(finest).values()):
                raise NotSeparableError
        self.measured = 0
        self.zero: Usage = (0,) * len(self.axes)
        self.origin = self.zero
        origin = self._view(self.first, {})
        if origin is None:
            raise NotSeparableError
        self.origin = self._usage(origin)
        self.capacity = _subtract(tuple(self.context.capacities[axis] for axis in self.axes), self.origin)
        # Ties compare regions in path order, so choose for them in that order.
        self.regions = sorted(
            (_Region(self, index, node) for index, node in enumerate(self.nodes)), key=lambda region: region.path
        )
        self._shared_frontier = cache(self._combine_frontiers)

    def _view(self, family: PageFamily[Any, Any], selected: Mapping[OccurrenceId, int]) -> MeasuredView | None:
        self.measured += 1
        pages = {identity: selected.get(identity, 0) for identity in self.identities}
        ((_, visible),) = family.combinations(self.context, pages)
        visible = family.contextualize(visible, FamilyLayout(family, self.context).for_view(pages), self.context)
        view = measure_view(visible, family, self.node_by_identity, self.certifier.rules, self.context)
        if isinstance(view, tuple):
            return None
        if any(
            resources and any(scope.path[: len(identity.path)] == identity.path for identity in self.identities)
            for scope, resources in view.evaluation.scoped_resources.items()
        ):
            # Siblings that show the same attachment pay for it once.
            raise NotSeparableError
        if selected and not self.rules.separates_regions(visible):
            raise NotSeparableError
        return view

    def _usage(self, view: MeasuredView) -> Usage:
        cost = view.evaluation.cost + view.checks.reserved
        return tuple(cost.get(axis) - used for axis, used in zip(self.axes, self.origin, strict=True))

    def _with_pages(self, index: int, start: int, end: int, count: int) -> PageFamily[Any, Any]:
        identity = self.identities[index]
        region = self.first.regions[identity]
        fragment = slice_fragment(self.nodes[index], start, end, self.context)
        # Only the measured page is visible; the others just have to exist.
        region = replace(region, pages=(fragment,) * count, anchors=region.anchors * count)
        return PageFamily(self.first.root, {**self.first.regions, identity: region})

    def measure(self, index: int, start: int, end: int) -> tuple[Usage, int] | None:
        """Return a page's usage and characters without its controls, or None if it breaks a limit of its own."""
        view = self._view(self._with_pages(index, start, end, 1), {})
        if view is None:
            return None
        characters = view.checks.costs[self.identities[index]].get(Axis.DISPLAY_TEXT)
        return self._usage(view), characters

    def controls(self, index: int, page: int, count: int) -> Usage | None:
        """Measure what the page controls add, which depends only on the page number and count."""
        end = (self.nodes[index].legal_ends or (0,))[0]
        view = self._view(self._with_pages(index, 0, end, count), {self.identities[index]: page})
        return None if view is None else self._usage(view)

    def pack(self) -> tuple[Cuts, ...] | None:
        """Return the best cuts in region order, or None when it is proven that nothing fits."""
        if not _within(self.zero, self.capacity):
            return None
        most = sum(len(region.ends) for region in self.regions)
        checked = self.first_pages_only
        for total in range(len(self.regions), most + 1):
            if best := min(self._layouts(total), default=None):
                cuts = {
                    region.index: tuple(-end for end in key) for region, key in zip(self.regions, best, strict=True)
                }
                return tuple(cuts[index] for index in range(len(self.regions)))
            # Long text has thousands of smallest pages, so measure them all only once that at most doubles the cost.
            if not checked and self.measured >= most:
                checked = True
                if not self._smallest_pages_fit():
                    return None
        if any(region.left_out_short for region in self.regions):
            raise OnlyShortPagesError
        return None

    def split_evenly(self) -> tuple[Cuts, ...] | None:
        """Return cuts that give each region an equal share of the space, or None if some region needs more.

        This takes far less work than `pack`, but says nothing about whether better cuts exist.
        """
        self.allow_short_pages()
        share = tuple(space // len(self.regions) for space in self.capacity)
        cuts: dict[int, Cuts] = {}
        for region in self.regions:
            most = len(region.ends)
            count = 1
            while (filled := region.fill(share, count)) is None and count < most:
                count = min(count * 2, most)
            if filled is None:
                return None
            low = count // 2
            while count - low > 1:
                middle = (low + count) // 2
                if (fewer := region.fill(share, middle)) is None:
                    low = middle
                else:
                    count, filled = middle, fewer
            cuts[region.index] = filled[0]
        return tuple(cuts[index] for index in range(len(self.regions)))

    def allow_short_pages(self) -> None:
        """Use pages that have less on them than the author asked for, so that `pack` finds any layout that fits."""
        for region in self.regions:
            region.allow_short = True
            region.left_out_short = False
            region.fits_alone.cache_clear()
            region.frontier.cache_clear()
        self._shared_frontier.cache_clear()

    def _smallest_pages_fit(self) -> bool:
        """Whether each unit fits beside the siblings' largest units, which some view has to show."""
        needed = self.zero
        for region in self.regions:
            peak = self.zero
            for start, end in pairwise((0, *region.ends)):
                if end in region.settled:
                    continue
                if (measured := region.page(start, end)) is None:
                    raise NotSeparableError
                peak = _peak(peak, measured[0])
            needed = _add(needed, peak)
        return _within(needed, self.capacity)

    def _layouts(self, total: int) -> Iterator[tuple[Cuts, ...]]:
        """Yield the preferred cuts for each way to share `total` pages, negated so that the least is best."""
        for counts in self._shares(total, len(self.regions)):
            left = self.capacity
            chosen: list[Cuts] = []
            for position, (region, count) in enumerate(zip(self.regions, counts, strict=True)):
                fills = (
                    region.fill(_subtract(left, others), count)
                    for others in self._shared_frontier(counts[position + 1 :])
                    if _within(others, left)
                )
                options = [(tuple(-end for end in cuts), used) for cuts, used in filter(None, fills)]
                if not options:
                    break
                key, used = min(options)
                chosen.append(key)
                left = _subtract(left, used)
            else:
                yield tuple(chosen)

    def _shares(self, total: int, regions: int) -> Iterator[tuple[int, ...]]:
        """Yield page counts for the last `regions` regions that add up to `total` and can each fit alone."""
        if not regions:
            if not total:
                yield ()
            return
        region = self.regions[-regions]
        for count in range(1, min(len(region.ends), total - regions + 1) + 1):
            if region.fits_alone(count):
                for others in self._shares(total - count, regions - 1):
                    yield (count, *others)

    def _combine_frontiers(self, counts: tuple[int, ...]) -> tuple[Usage, ...]:
        """The least space the last regions can do with together, at these page counts."""
        if not counts:
            return (self.zero,)
        return _undominated(
            {
                joint
                for used in self.regions[-len(counts)].frontier(counts[0])
                for others in self._shared_frontier(counts[1:])
                if _within(joint := _add(used, others), self.capacity)
            },
            self.context,
        )
