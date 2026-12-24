"""Divide a message's room between several pagers, when no page size is known in advance."""

from collections.abc import Iterable, Iterator
from operator import add, le, neg, sub

from squid_ui.planning.composition import PlanningContext
from squid_ui.planning.fragments import FragmentTree
from squid_ui.planning.region_costs import RegionCosts
from squid_ui.planning.resources import ResourceCost

type _Cost = tuple[int, ...]
"""One amount for each limited axis of the message."""


def _plus(left: _Cost, right: _Cost) -> _Cost:
    return tuple(map(add, left, right, strict=True))


def _minus(left: _Cost, right: _Cost) -> _Cost:
    return tuple(map(sub, left, right, strict=True))


def _fits(cost: _Cost, room: _Cost) -> bool:
    return all(map(le, cost, room, strict=True))


def _cheapest(costs: Iterable[_Cost]) -> tuple[_Cost, ...]:
    """Drop every cost that another one matches or beats on all axes."""
    kept: list[_Cost] = []
    # In this order, only an earlier cost can beat a later one.
    for cost in sorted(set(costs)):
        if not any(_fits(other, cost) for other in kept):
            kept.append(cost)
    return tuple(kept)


class _Region[R, P]:
    """One pager's page costs, and what each page count needs from the message."""

    def __init__(self, node: FragmentTree[R, P], costs: RegionCosts[R, P], context: PlanningContext) -> None:
        self.identity = node.candidate.offer.occurrence.identity
        self.ends = node.legal_ends
        self.starts = (0, *node.legal_ends[:-1])
        self.costs = costs
        self.context = context
        contract = node.candidate.offer.region
        assert contract is not None
        self.max_units = contract.max_units
        self.axes = tuple(context.capacities)
        self.room: _Cost = ()
        """The most one page can spend while every other region shows its smallest possible page."""
        self.fewest = 1
        """A page count that this region cannot go below."""
        self._content: dict[int, list[_Cost]] = {}
        self._needs: dict[int, tuple[_Cost, ...]] = {}
        self._plain = self._vector(self._content_cost(0, 0) or ResourceCost())

    def _vector(self, cost: ResourceCost) -> _Cost:
        return tuple(cost.get(axis) for axis in self.axes)

    def _content_cost(self, first: int, last: int) -> ResourceCost | None:
        """The cost of a page without navigation, or None if no page can hold these units together."""
        start, end = self.starts[first], self.ends[last]
        if self.max_units is not None and end - start > self.max_units:
            return None
        return self.costs.content(self.identity, start, end)

    def smallest(self) -> _Cost | None:
        """An amount that some page must spend on each axis, or None if a unit fits on no page."""
        units: list[_Cost] = []
        for index in range(len(self.ends)):
            cost = self._content_cost(index, index)
            if cost is None:
                return None
            units.append(self._vector(cost))
        return tuple(map(max, *units, strict=True)) if len(units) > 1 else units[0]

    def limit(self, room: _Cost) -> None:
        self.room = room
        start = self.fewest = 0
        while start < len(self.ends):
            start += len(self._pages_from(start))
            self.fewest += 1

    def _pages_from(self, first: int) -> list[_Cost]:
        """Content costs of the pages starting at one unit, stopping when a longer page cannot fit."""
        if (known := self._content.get(first)) is not None:
            return known
        pages: list[_Cost] = []
        for last in range(first, len(self.ends)):
            cost = self._content_cost(first, last)
            if cost is None or not _fits(vector := self._vector(cost), self.room):
                break
            pages.append(vector)
        self._content[first] = pages
        return pages

    def _navigation(self, page: int, count: int) -> _Cost | None:
        measured = self.costs.page(self.identity, 0, self.ends[0], page, count)
        if isinstance(measured, tuple):
            return None
        return _minus(self._vector(measured.cost), self._plain)

    def needs(self, count: int) -> tuple[_Cost, ...]:
        """The cheapest amounts of room that let this region use exactly `count` pages."""
        if (known := self._needs.get(count)) is not None:
            return known
        size = len(self.ends)
        # What the pages so far need, by where the next page starts.
        reached: dict[int, tuple[_Cost, ...]] = {0: ((),)}
        for page in range(count):
            navigation = self._navigation(page, count)
            if navigation is None:
                reached = {}
                break
            found: dict[int, list[_Cost]] = {}
            for start, previous in reached.items():
                pages = self._pages_from(start)
                self.context.work.consume(1 + len(pages) * len(previous))
                for offset, content in enumerate(pages, start + 1):
                    # Every later page needs a unit, and the last page takes the rest.
                    if size - offset < count - page - 1:
                        break
                    if page == count - 1 and offset != size:
                        continue
                    cost = _plus(content, navigation)
                    if not _fits(cost, self.room):
                        break
                    found.setdefault(offset, []).extend(
                        tuple(map(max, cost, so_far, strict=True)) if so_far else cost for so_far in previous
                    )
            reached = {start: _cheapest(options) for start, options in found.items()}
        result = self._needs[count] = reached.get(size, ())
        return result

    def fill(self, count: int, room: _Cost) -> tuple[int, ...] | None:
        """Use exactly `count` pages, each holding as much as `room` and the later pages allow."""
        size = len(self.ends)
        cuts: list[int] = []
        start = 0
        for page in range(count):
            navigation = self._navigation(page, count)
            assert navigation is not None, "needs() measured this page count"
            pages = self._pages_from(start)[: size - start - (count - page - 1)]
            self.context.work.consume(1 + len(pages))
            fitting = 0
            while fitting < len(pages) and _fits(_plus(pages[fitting], navigation), room):
                fitting += 1
            if not fitting:
                return None
            start += fitting
            cuts.append(self.ends[start - 1])
        return tuple(cuts) if start == size else None

    def spent(self, cuts: tuple[int, ...]) -> _Cost:
        """The most that any of these pages spends on each axis."""
        spent: _Cost = ()
        start = 0
        for page, end in enumerate(cuts):
            navigation = self._navigation(page, len(cuts))
            assert navigation is not None, "needs() measured this page count"
            last = self.ends.index(end)
            cost = _plus(self._pages_from(start)[last - start], navigation)
            spent = tuple(map(max, spent, cost, strict=True)) if spent else cost
            start = last + 1
        return spent


class PageSharing[R, P]:
    """Find the fewest page turns over all regions, then fill early pages first.

    Regions add up, so a view fits when the regions' most expensive pages fit together.
    Each region therefore only has to say how much room every page count needs. The best
    division is the cheapest combination of those needs with the fewest turns.
    """

    def __init__(
        self, regions: tuple[FragmentTree[R, P], ...], costs: RegionCosts[R, P], context: PlanningContext
    ) -> None:
        self.context = context
        self.parts = [_Region(node, costs, context) for node in regions]
        # Ties go to the layout whose earliest region, in this order, has the fullest early pages.
        self.order = sorted(self.parts, key=lambda region: region.identity.path)
        self.room = tuple(capacity - costs.fixed.get(axis) for axis, capacity in context.capacities.items())
        self._shared: dict[tuple[int, int], tuple[_Cost, ...]] = {}

    def solve(self) -> tuple[tuple[int, ...], ...] | None:
        """Return cuts in the original region order, or None when no cuts fit.

        Raises:
            SharedPageError: If a page's cost depends on the other regions.
        """
        smallest: list[_Cost] = []
        for region in self.order:
            if (cost := region.smallest()) is None:
                return None
            smallest.append(cost)
        spare = self.room
        for cost in smallest:
            spare = _minus(spare, cost)
        if any(amount < 0 for amount in spare):
            return None
        for region, cost in zip(self.order, smallest, strict=True):
            region.limit(_plus(spare, cost))
        fewest = sum(region.fewest for region in self.order)
        most = sum(len(region.ends) for region in self.order)
        for total in range(fewest, most + 1):
            if any(_fits(needs, self.room) for needs in self._needs(0, total)):
                return self._cuts(total)
        return None

    def _counts(self, index: int, total: int) -> Iterator[int]:
        """Page counts for one region that leave the later ones a possible total."""
        region, later = self.order[index], self.order[index + 1 :]
        low = max(region.fewest, total - sum(len(other.ends) for other in later))
        high = min(len(region.ends), total - sum(other.fewest for other in later))
        yield from range(low, high + 1)

    def _needs(self, index: int, total: int) -> tuple[_Cost, ...]:
        """The cheapest room for this region and every later one, using `total` pages between them."""
        if index == len(self.order):
            return ((0,) * len(self.room),)
        key = (index, total)
        if (known := self._shared.get(key)) is not None:
            return known
        found: list[_Cost] = []
        for count in self._counts(index, total):
            if not (own := self.order[index].needs(count)):
                continue
            later = self._needs(index + 1, total - count)
            self.context.work.consume(1 + len(own) * len(later))
            found.extend(needs for mine in own for others in later if _fits(needs := _plus(mine, others), self.room))
        result = self._shared[key] = _cheapest(found)
        return result

    def _cuts(self, total: int) -> tuple[tuple[int, ...], ...]:
        room = self.room
        chosen: dict[int, tuple[int, ...]] = {}
        for index, region in enumerate(self.order):
            options = [
                (tuple(map(neg, cuts)), count, cuts)
                for count in self._counts(index, total)
                if region.needs(count)
                for others in self._needs(index + 1, total - count)
                if (cuts := region.fill(count, _minus(room, others))) is not None
            ]
            _, count, cuts = min(options)
            chosen[id(region)] = cuts
            total -= count
            room = _minus(room, region.spent(cuts))
        return tuple(chosen[id(region)] for region in self.parts)
