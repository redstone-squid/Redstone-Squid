"""Speed-size standings for configurations competing at one exact opening."""

from bisect import bisect_left, bisect_right
from collections import defaultdict
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from operator import attrgetter

from squid.core.records.domain.comparison import RecordContest
from squid.core.records.domain.comparison import ranked_timings as ranked_timings
from squid.core.records.domain.models import Candidate, CandidateGap, RecordFact, RecordResolution


def timing_rank(timings: Sequence[int | None]) -> tuple[tuple[bool, int], ...]:
    """Sort timings in priority order, with unknowns after all measured values."""
    return tuple((value is None, value or 0) for value in timings)


@dataclass(frozen=True, slots=True)
class FrontierPoint:
    """Configurations achieving one undominated performance at this opening."""

    volume: int
    timings: tuple[int | None, ...]
    holder_ids: tuple[int, ...]
    tied_ids: tuple[int, ...]

    def by_build(self, build_of: Callable[[int], int]) -> FrontierPoint:
        resolution = RecordResolution(self.holder_ids, self.tied_ids).by_build(build_of)
        return replace(self, holder_ids=resolution.holder_ids, tied_ids=resolution.tied_ids)


@dataclass(frozen=True, slots=True)
class FrontierResolution:
    """Undominated points in increasing volume, with gaps in the comparisons."""

    points: tuple[FrontierPoint, ...] = ()
    gaps: tuple[CandidateGap, ...] = ()

    def as_record(self) -> RecordResolution:
        """Summarize standing across points for build listings and subscriptions."""
        if not self.points:
            return RecordResolution()
        holders = {id for point in self.points for id in point.holder_ids}
        ties = {id for point in self.points for id in point.tied_ids}
        return RecordResolution(tuple(sorted(holders)), tuple(sorted(ties - holders)), self.gaps)

    def by_build(self, build_of: Callable[[int], int]) -> FrontierResolution:
        gaps = {CandidateGap(build_of(gap.build_id), gap.field) for gap in self.gaps}
        return FrontierResolution(
            tuple(point.by_build(build_of) for point in self.points),
            tuple(sorted(gaps, key=attrgetter("build_id", "field"))),
        )


def resolve_frontier(candidates: Iterable[Candidate], methods: Sequence[str]) -> FrontierResolution:
    """Sweep volume budgets, keeping each strict improvement in ranked speed."""
    measured: dict[int, list[Candidate]] = defaultdict(list)
    bounded: list[Candidate] = []
    timings: dict[int, tuple[int | None, ...]] = {}
    for candidate in candidates:
        values = ranked_timings(candidate, methods)
        if values is None:
            continue
        timings[candidate.build_id] = values
        if candidate.fixed_volume is not None:
            measured[candidate.fixed_volume].append(candidate)
        else:
            bounded.append(candidate)

    def fastest(entrants: list[Candidate]) -> RecordContest:
        contest = RecordContest(entrants)
        contest.keep_fastest(timings, methods)
        return contest

    points: list[FrontierPoint] = []
    # Keep every matching configuration for date ties and missing-field comparisons.
    point_candidates: list[list[Candidate]] = []
    gaps: set[CandidateGap] = set()
    for volume, newcomers in sorted(measured.items()):
        previous = point_candidates[-1] if point_candidates else []
        contest = fastest(previous + newcomers)
        gaps.update(contest.gaps)
        if previous and timings[previous[0].build_id] == timings[contest.active[0].build_id]:
            continue
        point_candidates.append(contest.active)
        values = timings[contest.active[0].build_id]
        result = contest.finish()
        gaps.update(result.gaps)
        points.append(FrontierPoint(volume, values, result.holder_ids, result.tied_ids))

    # Probe each incomplete volume independently at its most competitive possible
    # size. The last affordable point has the fastest time at that budget.
    volumes = [point.volume for point in points]
    for candidate in bounded:
        minimum = candidate.minimum_volume or 1
        index = bisect_right(volumes, minimum) - 1
        previous = point_candidates[index] if index >= 0 else []
        contest = fastest([*previous, candidate])
        missing = {gap for gap in contest.gaps if gap.build_id == candidate.build_id}
        if candidate in contest.active and previous and volumes[index] < minimum:
            # An equal time at a larger volume cannot set a point.
            competitive = timings[candidate.build_id] != points[index].timings
        else:
            competitive = candidate in contest.active
        if competitive or missing:
            gaps.add(CandidateGap(candidate.build_id, RecordFact.FIXED_VOLUME))
            gaps.update(missing)

    return FrontierResolution(tuple(points), tuple(sorted(gaps, key=attrgetter("build_id", "field"))))


@dataclass(frozen=True, slots=True)
class FrontierPeriod:
    """The time during which a dated performance had a place on the frontier."""

    volume: int
    timings: tuple[int | None, ...]
    holder_ids: tuple[int, ...]
    held_from: datetime
    held_until: datetime | None = None

    def by_build(self, build_of: Callable[[int], int]) -> FrontierPeriod:
        return replace(self, holder_ids=tuple(sorted({build_of(id) for id in self.holder_ids})))


def reconstruct_frontier_history(candidates: Iterable[Candidate], methods: Sequence[str]) -> tuple[FrontierPeriod, ...]:
    """Insert dated performances in batches, closing only the points each batch beats."""
    by_date: dict[datetime, list[Candidate]] = defaultdict(list)
    for candidate in candidates:
        if candidate.completion_at is not None and candidate.fixed_volume is not None:
            by_date[candidate.completion_at].append(candidate)
    periods: list[FrontierPeriod] = []
    volumes: list[int] = []
    active: dict[int, int] = {}
    for date, batch in sorted(by_date.items()):
        for point in resolve_frontier(batch, methods).points:
            start = bisect_left(volumes, point.volume)
            rank = timing_rank(point.timings)
            # A matching performance at a later date adds a tie but leaves the
            # original holder's period intact.
            affordable = bisect_right(volumes, point.volume) - 1
            if affordable >= 0 and timing_rank(periods[active[volumes[affordable]]].timings) <= rank:
                continue
            end = start
            while end < len(volumes):
                period_index = active[volumes[end]]
                if timing_rank(periods[period_index].timings) < rank:
                    break
                periods[period_index] = replace(periods[period_index], held_until=date)
                del active[volumes[end]]
                end += 1
            volumes[start:end] = [point.volume]
            active[point.volume] = len(periods)
            periods.append(FrontierPeriod(point.volume, point.timings, point.holder_ids, date))
    return tuple(periods)
