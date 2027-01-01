"""Speed-size results for configurations competing at one exact opening."""

from bisect import bisect_left, bisect_right
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from operator import attrgetter

from squid.core.records.domain.comparison import RecordContest
from squid.core.records.domain.comparison import ranked_timings as ranked_timings
from squid.core.records.domain.models import Candidate, MissingFact, Ranking, RecordFact


def volume_rank(volume: int | None) -> tuple[bool, int]:
    """Sort unknown volumes after all measured volumes."""
    return volume is None, volume or 0


def timing_rank(timings: Sequence[float | None]) -> tuple[tuple[bool, float], ...]:
    """Sort timings in priority order, with unknowns after all measured values."""
    return tuple((value is None, value or 0) for value in timings)


@dataclass(frozen=True, slots=True)
class Performance:
    """The measured volume and ranked timings of a frontier point."""

    volume: int | None
    timings: tuple[float | None, ...]
    """In game ticks. A flying machine has one, its game ticks per block."""

    def dominates(self, other: Performance) -> bool:
        return (
            self != other
            and volume_rank(self.volume) <= volume_rank(other.volume)
            and timing_rank(self.timings) <= timing_rank(other.timings)
        )


@dataclass(frozen=True, slots=True)
class FrontierPoint:
    """Configurations achieving one undominated performance at this opening."""

    volume: int | None
    timings: tuple[float | None, ...]
    """In game ticks. A flying machine has one, its game ticks per block."""
    holder_ids: tuple[int, ...]
    tied_ids: tuple[int, ...]

    @property
    def performance(self) -> Performance:
        return Performance(self.volume, self.timings)


@dataclass(frozen=True, slots=True)
class Frontier:
    """Undominated points in increasing volume, with gaps in the comparisons."""

    points: tuple[FrontierPoint, ...] = ()
    gaps: tuple[MissingFact, ...] = ()

    def as_record(self) -> Ranking:
        """Summarize result across points for build listings and subscriptions."""
        if not self.points:
            return Ranking()
        holders = {id for point in self.points for id in point.holder_ids}
        ties = {id for point in self.points for id in point.tied_ids}
        return Ranking(tuple(sorted(holders)), tuple(sorted(ties - holders)), self.gaps)


def resolve_frontier(candidates: Iterable[Candidate], methods: Sequence[str]) -> Frontier:
    """Sweep volume budgets, keeping each strict improvement in ranked speed.

    An unknown volume sorts last, so it can only earn the fastest endpoint.
    An unknown timing sorts last, so it can only earn the smallest endpoint.
    """
    measured: dict[int, list[Candidate]] = defaultdict(list)
    bounded: list[Candidate] = []
    timings: dict[int, tuple[float | None, ...]] = {}
    for candidate in candidates:
        values = ranked_timings(candidate, methods)
        if candidate.fixed_volume is not None:
            measured[candidate.fixed_volume].append(candidate)
        elif values is not None:
            bounded.append(candidate)
        else:
            continue
        timings[candidate.entrant_id] = values if values is not None else (None,) * len(methods)

    def fastest(entrants: list[Candidate]) -> RecordContest:
        contest = RecordContest(entrants)
        contest.keep_fastest(timings, methods)
        return contest

    points: list[FrontierPoint] = []
    # Keep every matching configuration for date ties and missing-field comparisons.
    point_candidates: list[list[Candidate]] = []
    gaps: set[MissingFact] = set()
    volumes: list[int] = []
    for volume, newcomers in sorted(measured.items()):
        previous = point_candidates[-1] if point_candidates else []
        contest = fastest(previous + newcomers)
        gaps.update(contest.gaps)
        if previous and timings[previous[0].entrant_id] == timings[contest.active[0].entrant_id]:
            continue
        point_candidates.append(contest.active)
        volumes.append(volume)
        values = timings[contest.active[0].entrant_id]
        result = contest.finish()
        gaps.update(result.gaps)
        points.append(FrontierPoint(volume, values, result.holder_ids, result.tied_ids))

    # Probe each incomplete volume independently at its most competitive possible
    # size. The last affordable point has the fastest time at that budget.
    for candidate in bounded:
        minimum = candidate.minimum_volume or 1
        index = bisect_right(volumes, minimum) - 1
        previous = point_candidates[index] if index >= 0 else []
        contest = fastest([*previous, candidate])
        missing = {gap for gap in contest.gaps if gap.build_id == candidate.entrant_id}
        if candidate in contest.active and previous and volumes[index] < minimum:
            # An equal time at a larger volume cannot set a point.
            competitive = timings[candidate.entrant_id] != points[index].timings
        else:
            competitive = candidate in contest.active
        if competitive or missing:
            gaps.add(MissingFact(candidate.entrant_id, RecordFact.FIXED_VOLUME))
            gaps.update(missing)

    if bounded:
        previous = point_candidates[-1] if point_candidates else []
        contest = fastest(previous + bounded)
        values = timings[contest.active[0].entrant_id]
        if not previous or timing_rank(values) < timing_rank(points[-1].timings):
            result = contest.finish()
            gaps.update(result.gaps)
            points.append(FrontierPoint(None, values, result.holder_ids, result.tied_ids))

    return Frontier(tuple(points), tuple(sorted(gaps, key=attrgetter("build_id", "field"))))


@dataclass(frozen=True, slots=True)
class HolderPeriod:
    """A time when the same builds held a record, reconstructed from completion dates.

    A frontier has one period for each `performance`, and these overlap. Other records have at
    most one period at a time. `configuration_ids` are the winning door configurations when the
    period began, or None for a record that compares whole builds.
    """

    build_ids: tuple[int, ...]
    held_from: datetime
    held_until: datetime | None = None
    configuration_ids: tuple[int, ...] | None = None
    performance: Performance | None = None


def reconstruct_frontier_history(candidates: Iterable[Candidate], methods: Sequence[str]) -> tuple[HolderPeriod, ...]:
    """Insert dated performances in batches, closing only the points each batch beats."""
    by_date: dict[datetime, list[Candidate]] = defaultdict(list)
    for candidate in candidates:
        if candidate.completion_at is not None:
            by_date[candidate.completion_at].append(candidate)
    periods: list[HolderPeriod] = []
    # The timing rank of each period's performance, by the same index.
    ranks: list[tuple[tuple[bool, float], ...]] = []
    volumes: list[tuple[bool, int]] = []
    active: dict[tuple[bool, int], int] = {}
    for date, batch in sorted(by_date.items()):
        owners = {c.entrant_id: c.build_id for c in batch}
        for point in resolve_frontier(batch, methods).points:
            volume = volume_rank(point.volume)
            start = bisect_left(volumes, volume)
            rank = timing_rank(point.timings)
            # A matching performance at a later date adds a tie but leaves the
            # original holder's period intact.
            affordable = bisect_right(volumes, volume) - 1
            if affordable >= 0 and ranks[active[volumes[affordable]]] <= rank:
                continue
            end = start
            while end < len(volumes):
                period_index = active[volumes[end]]
                if ranks[period_index] < rank:
                    break
                periods[period_index] = replace(periods[period_index], held_until=date)
                del active[volumes[end]]
                end += 1
            volumes[start:end] = [volume]
            active[volume] = len(periods)
            holders = tuple(sorted({owners[id] for id in point.holder_ids}))
            periods.append(HolderPeriod(holders, date, performance=point.performance))
            ranks.append(rank)
    return tuple(periods)
