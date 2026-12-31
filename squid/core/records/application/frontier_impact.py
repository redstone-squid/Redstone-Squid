"""What one build does to a speed-size frontier."""

from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import Literal, Self

from squid.core.records.domain import RecordFact
from squid.core.records.domain.frontier import Frontier, FrontierPoint

type FrontierRole = Literal["displaced", "matched", "smaller", "faster", "beaten_by"]


@dataclass(frozen=True)
class FrontierRival:
    """Another build's point that shows where the build stands.

    `displaced` points leave the frontier because of the build. A `matched` point has the same
    measurements. `smaller` and `faster` are the points next to the build's own. A build off the
    frontier has only `beaten_by`, the fastest point that is no bigger.
    """

    role: FrontierRole
    point: FrontierPoint
    unmeasured: RecordFact | None = None
    """A measurement this neighbour lacks, which could put the build off the frontier once known."""


@dataclass(frozen=True)
class FrontierImpact:
    """A build's place on a frontier, compared only with the points around it."""

    points: tuple[FrontierPoint, ...]
    """The build's points, smallest first, or its measurements alone when it earns none."""
    rivals: tuple[FrontierRival, ...]
    timings: tuple[RecordFact, ...]
    """What each point's timings measure, the one that ranks speed first."""
    is_new: bool = False
    """Whether no build has one of these points today."""
    ends: tuple[Literal["smallest", "fastest"], ...] = ()
    """The ends of the frontier the build's points reach."""
    previous: tuple[FrontierPoint, ...] = ()
    """The build's points before an edit, when the edit moves them."""

    @classmethod
    def compare(
        cls,
        build_id: int,
        before: Frontier | None,
        after: Frontier,
        timings: tuple[RecordFact, ...],
        measured: FrontierPoint,
    ) -> Self:
        """Place a build on the frontier `after` it competes; `measured` has its own size and timings."""
        existing = before.points if before is not None else ()
        own = [i for i, p in enumerate(after.points) if build_id in (*p.holder_ids, *p.tied_ids)]
        if not own:
            affordable = [
                p
                for p in after.points
                if p.volume is not None and measured.volume is not None and p.volume <= measured.volume
            ]
            return cls((measured,), tuple(FrontierRival("beaten_by", p) for p in affordable[-1:]), timings)

        points = tuple(after.points[i] for i in own)
        performances = {p.performance for p in points}
        remaining = {p.performance for p in after.points}
        rivals: list[FrontierRival] = []
        for point in existing:
            if (others := cls._others(point, build_id)) is None:
                continue
            if point.performance not in remaining:
                rivals.append(FrontierRival("displaced", others))
            elif point.performance in performances:
                rivals.append(FrontierRival("matched", others))
        ends: list[Literal["smallest", "fastest"]] = []
        if own[0] == 0:
            ends.append("smallest")
        else:
            smaller = after.points[own[0] - 1]
            rivals.append(FrontierRival("smaller", smaller, timings[0] if smaller.timings[0] is None else None))
        if own[-1] + 1 == len(after.points):
            ends.append("fastest")
        else:
            faster = after.points[own[-1] + 1]
            rivals.append(FrontierRival("faster", faster, RecordFact.FIXED_VOLUME if faster.volume is None else None))
        is_new = not performances <= {p.performance for p in existing}
        return cls(points, tuple(rivals), timings, is_new=is_new, ends=tuple(ends))

    @staticmethod
    def _others(point: FrontierPoint, build_id: int) -> FrontierPoint | None:
        """The point as held without the build, or None if only the build has it."""
        holders = tuple(i for i in point.holder_ids if i != build_id)
        ties = tuple(i for i in point.tied_ids if i != build_id)
        return replace(point, holder_ids=holders or ties, tied_ids=ties if holders else ()) if holders or ties else None

    @property
    def rival_ids(self) -> tuple[int, ...]:
        return tuple(dict.fromkeys(i for rival in self.rivals for i in rival.point.holder_ids))

    def moved_from(self, before: FrontierImpact) -> bool:
        """Whether an edit changed the build's points."""
        return [p.performance for p in self.points] != [p.performance for p in before.points]

    def with_deciding_timings(self) -> Self:
        """Keep the main timing, and any later one that separates the build from a point as fast as it."""
        own = (*self.points, *self.previous)
        shown = {0}
        for point in own:
            for other in (*own, *(rival.point for rival in self.rivals)):
                differing = [i for i, (a, b) in enumerate(zip(point.timings, other.timings, strict=True)) if a != b]
                shown.update(differing[:1])
        kept = sorted(shown)

        def trim(points: Sequence[FrontierPoint]) -> tuple[FrontierPoint, ...]:
            return tuple(replace(p, timings=tuple(p.timings[i] for i in kept)) for p in points)

        rivals = trim([rival.point for rival in self.rivals])
        return replace(
            self,
            points=trim(self.points),
            previous=trim(self.previous),
            rivals=tuple(replace(rival, point=point) for rival, point in zip(self.rivals, rivals, strict=True)),
            timings=tuple(self.timings[i] for i in kept),
        )
