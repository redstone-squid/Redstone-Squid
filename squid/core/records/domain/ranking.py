"""Compare record candidates in priority order.

A candidate without the primary metric does not compete. At every later
comparison, a candidate missing that fact loses to the candidates that have it,
and the result records the gap, because supplying the fact could make it win.
When no remaining candidate has the fact, the comparison is skipped and each of
them gets a gap, because the fact could separate them.

Candidates still level after every metric are ordered by completion date. The
earliest holds the record and the later ones are tied.
"""

from collections.abc import Iterable, Sequence
from dataclasses import replace
from typing import assert_never

from squid.core.records.domain.comparison import RecordContest, ranked_timings
from squid.core.records.domain.comparison import reduce_timing_variants as reduce_timing_variants
from squid.core.records.domain.frontier import resolve_frontier
from squid.core.records.domain.models import (
    Candidate,
    MissingFact,
    Ranking,
    RecordCriterion,
    RecordFact,
)


def resolve_smallest(candidates: Iterable[Candidate]) -> Ranking:
    """Resolve the fixed-volume record."""
    return _resolve_volume(candidates, RecordCriterion.SMALLEST, ())


def resolve_fastest(candidates: Iterable[Candidate], methods: Sequence[str]) -> Ranking:
    """Compare each build's slowest variant, using lower-priority methods only for ties.

    `methods` names timing slots in priority order and supplies gap field names.
    """
    return _fastest(RecordContest(list(candidates)), methods).finish()


def resolve_first(candidates: Iterable[Candidate]) -> Ranking:
    """Resolve the earliest provable completion date; identical dates share the record."""
    result = RecordContest([candidate for candidate in candidates if candidate.completion_at is not None]).finish()
    # Completion is this record's only metric, so later builds lost rather than tied.
    return replace(result, tied_ids=())


def resolve_fastest_smallest(candidates: Iterable[Candidate], methods: Sequence[str]) -> Ranking:
    """Resolve the fastest build in the minimum-volume pool."""
    return _resolve_volume(candidates, RecordCriterion.FASTEST_SMALLEST, methods)


def resolve_smallest_fastest(candidates: Iterable[Candidate], methods: Sequence[str]) -> Ranking:
    """Resolve the smallest build in the fastest-timing pool."""
    return _resolve_volume(candidates, RecordCriterion.SMALLEST_FASTEST, methods)


def _resolve_volume(candidates: Iterable[Candidate], criterion: RecordCriterion, methods: Sequence[str]) -> Ranking:
    confirmed: list[Candidate] = []
    bounded: list[Candidate] = []
    for candidate in candidates:
        if candidate.minimum_volume is None:
            confirmed.append(candidate)
        else:
            bounded.append(candidate)

    def rank(contest: RecordContest) -> Ranking:
        if criterion is RecordCriterion.SMALLEST_FASTEST:
            _fastest(contest, methods)
        else:
            contest.active = [c for c in contest.active if c.fixed_volume is not None]
        contest.keep_best(RecordFact.FIXED_VOLUME, lambda c: c.fixed_volume)
        if criterion is RecordCriterion.FASTEST_SMALLEST:
            _fastest(contest, methods)
        return contest.finish()

    contest = RecordContest(confirmed)
    result = rank(contest)
    if not result or not bounded:
        return result
    # Every holder matches the best value at each comparison, including
    # skipped metrics. One represents the entire field in independent trials
    # because those trials ignore gaps shared by all remaining candidates.
    holder = contest.active[0]
    gaps = list(result.gaps)
    for candidate in bounded:
        # Each unknown depth can independently be one block, while the other
        # unmeasured builds can be deeper. Use the title's normal tiebreaks.
        trial = replace(candidate, fixed_volume=candidate.minimum_volume, minimum_volume=None)
        possible = rank(RecordContest([holder, trial], report_shared_gaps=False))
        missing = [gap for gap in possible.gaps if gap.build_id == trial.entrant_id]
        if trial.entrant_id in possible.holder_ids or missing:
            gaps.append(MissingFact(trial.entrant_id, RecordFact.FIXED_VOLUME))
            gaps.extend(missing)
    return replace(result, gaps=tuple(sorted(set(gaps), key=lambda gap: (gap.build_id, gap.field))))


def _fastest(contest: RecordContest, methods: Sequence[str]) -> RecordContest:
    if RecordFact.SPEED in methods:
        contest.active = [c for c in contest.active if c.pace is not None]
        contest.keep_best(RecordFact.SPEED, lambda c: c.pace)
        return contest
    timings = {c.entrant_id: values for c in contest.active if (values := ranked_timings(c, methods)) is not None}
    contest.keep_fastest(timings, methods)
    return contest


def resolve_record(criterion: RecordCriterion, candidates: Iterable[Candidate], methods: Sequence[str]) -> Ranking:
    """Apply a record's comparison order using the kind's timing methods."""
    if RecordFact.SPEED in methods:
        # A flying machine's size and speed break each other's ties.
        if criterion is RecordCriterion.SMALLEST:
            return resolve_fastest_smallest(candidates, methods)
        if criterion is RecordCriterion.FASTEST:
            return resolve_smallest_fastest(candidates, methods)
    match criterion:
        case RecordCriterion.FIRST:
            return resolve_first(candidates)
        case RecordCriterion.SMALLEST:
            return resolve_smallest(candidates)
        case RecordCriterion.FASTEST:
            return resolve_fastest(candidates, methods)
        case RecordCriterion.FASTEST_SMALLEST:
            return resolve_fastest_smallest(candidates, methods)
        case RecordCriterion.SMALLEST_FASTEST:
            return resolve_smallest_fastest(candidates, methods)
        case RecordCriterion.FRONTIER:
            return resolve_frontier(candidates, methods).as_record()
        case _:
            assert_never(criterion)
