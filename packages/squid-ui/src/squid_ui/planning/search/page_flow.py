"""Fill one region's pages by measuring them, when no page size is known in advance."""

from bisect import bisect_right
from dataclasses import dataclass, replace
from itertools import pairwise
from typing import Any

from squid_ui.errors import LayoutSearchExhaustedError
from squid_ui.planning.allocation import PageFamily
from squid_ui.planning.certification import FamilyCertifier
from squid_ui.planning.composition import PlanningContext
from squid_ui.planning.fragments import slice_fragment
from squid_ui.planning.search.partitions import PartitionTask


@dataclass(frozen=True, slots=True)
class Packing:
    cuts: tuple[int, ...]
    fewest: bool
    """Whether every smaller page count was measured and failed."""


class PageFlow[R, P]:
    """Pack pages front to back, extending each one until the target rejects it.

    A page never gets cheaper by holding more, and its chrome depends only on its
    number and the page count. For a given count, full early pages therefore leave the
    least for later ones: if they cannot cover the region, no cuts with that count can.
    """

    def __init__(
        self, task: PartitionTask[R, P], certifier: FamilyCertifier[R, P, Any, Any, Any, Any], context: PlanningContext
    ) -> None:
        (self.node,) = task.regions
        self.identity = self.node.candidate.offer.occurrence.identity
        self.certifier = certifier
        self.context = context
        self.size = len(self.node.units)
        self.whole = PageFamily.from_cuts(task.candidate, task.regions, ((self.size,),), context)
        self.ends: dict[int, int] = {}
        """Where the page from each start last ended, as the first guess for another count."""
        self.stuck = 0
        """The legal end that the last failed packing could not reach."""

    def _fits(self, start: int, end: int, page: int, count: int) -> bool:
        fragment = slice_fragment(self.node, start, end, self.context)
        region = self.whole.regions[self.identity]
        # Only the measured page is visible; the others just have to exist.
        region = replace(region, pages=(fragment,) * count, anchors=region.anchors * count)
        family = PageFamily(self.whole.root, {self.identity: region})
        return self.certifier.page_fits(family, {self.identity: self.node}, {self.identity: page})

    def _fill(self, count: int, *, stop: bool) -> tuple[int, ...] | None:
        """Return the page ends, which exceed `count` when it is too few and `stop` is unset."""
        legal = self.node.legal_ends
        cuts = list(self.node.settled)
        first = len(cuts)
        previous = start = cuts[-1] if cuts else 0
        while start < self.size:
            if stop and len(cuts) == count:
                return None
            page = min(len(cuts), count - 1)
            # Every later page needs a unit of its own.
            limit = len(legal) - max(1, count - len(cuts))
            guess = bisect_right(legal, self.ends.get(start, start + start - previous)) - 1
            if page == count - 1:
                # The rest is often many pages long. Measuring a little more than one page usually rules it out.
                past = guess + 1
                if (past >= len(legal) - 1 or self._fits(start, legal[past], page, count)) and self._fits(
                    start, self.size, page, count
                ):
                    return (*cuts, self.size)
                if stop:
                    return None
                # A page that does not finish the region has another after it.
                page -= 1
            low, high = first - 1, limit + 1
            probe, step = min(max(first, guess), limit), 1
            while high - low > 1:
                if self._fits(start, legal[probe], page, count):
                    low, target = probe, probe + step
                else:
                    high, target = probe, probe - step
                step *= 2
                probe = target if low < target < high else (low + high) // 2
            if low < first:
                self.stuck = first
                return None
            previous, start = start, legal[low]
            self.ends[previous] = start
            cuts.append(start)
            first = low + 1
        return tuple(cuts)

    def _too_few(self, cuts: tuple[int, ...], count: int) -> bool:
        """Rule out `count` pages by showing that none could end later than the page at its place in `cuts`.

        This takes one small measurement per page. A false result proves nothing.
        """
        legal = self.node.legal_ends
        return not any(
            self._fits(start, legal[bisect_right(legal, end)], page, count)
            for page, (start, end) in enumerate(pairwise((0, *cuts[:count])))
            if page >= len(self.node.settled)
        )

    def impossible(self) -> bool:
        """Show that no cuts fit, because the content where packing stopped fits on no page.

        Call this after `pack` returns None. The first page must also hold everything before that
        content, and the last page everything after it. A false result proves nothing.
        """
        if self.node.settled:
            return False
        legal, index = self.node.legal_ends, self.stuck
        start, end = legal[index - 1] if index else 0, legal[index]
        return not any(
            self._fits(start if before else 0, end if after else self.size, before, before + 1 + after)
            for before in range(index + 1)
            for after in range(len(legal) - index)
            if before or after
        )

    def pack(self) -> Packing | None:
        """Return the fullest-first cuts, or None when some unit does not fit on any page."""
        fewest = max(2, len(self.node.settled) + 1)
        count = fewest
        failed = {1}
        while (cuts := self._fill(count, stop=False)) is None or len(cuts) != count:
            if cuts is None:
                return None
            failed.add(count)
            count = len(cuts)
        try:
            for fewer in range(fewest, count):
                if fewer in failed or self._too_few(cuts, fewer):
                    continue
                if (better := self._fill(fewer, stop=True)) is not None:
                    return Packing(better, fewest=True)
        except LayoutSearchExhaustedError:
            return Packing(cuts, fewest=False)
        return Packing(cuts, fewest=True)
