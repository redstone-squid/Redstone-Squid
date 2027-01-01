"""Timing variant reduction and priority comparisons shared by record resolvers."""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime

from squid.core.records.domain.models import (
    Candidate,
    MissingFact,
    Ranking,
    RecordFact,
    TimingReduction,
    TimingVariant,
)


def reduce_timing_variants(variants: Sequence[TimingVariant]) -> TimingReduction:
    """Select the slowest timing variant by comparing methods in priority order.

    Variants without a primary timing are excluded. At each position, retain only
    variants tied for the largest value. Thus (5, 2) is slower than (4, 8), even
    though its second method is faster. Missing data among the remaining variants
    stops comparison and leaves that position and the rest unknown.

    Once one variant remains, copy its remaining values, including unknowns.
    `missing_index` identifies a blocked comparison, not every unknown value in
    the returned timing.
    """
    active = [variant for variant in variants if variant.values[0] is not None]
    if not active:
        return TimingReduction(timing=None, missing_index=0)

    if len(active) == 1:
        return TimingReduction(timing=active[0])

    reduced: list[int | None] = []
    width = max(len(variant.values) for variant in active)
    for index in range(width):
        values = [variant.values[index] if index < len(variant.values) else None for variant in active]
        if any(value is None for value in values):
            reduced.extend([None] * (width - index))
            return TimingReduction(timing=TimingVariant(tuple(reduced)), missing_index=index)

        known_values = [value for value in values if value is not None]
        slowest = max(known_values)
        reduced.append(slowest)
        active = [variant for variant, value in zip(active, known_values, strict=True) if value == slowest]
        if len(active) == 1:
            only = active[0]
            reduced.extend(only.values[index + 1 :])
            reduced.extend([None] * (width - len(reduced)))
            return TimingReduction(timing=TimingVariant(tuple(reduced)))

    return TimingReduction(timing=TimingVariant(tuple(reduced)))


def ranked_timings(candidate: Candidate, methods: Sequence[str]) -> tuple[float | None, ...] | None:
    """Return the slowest timing in method order, padded to the category's width.

    A flying machine's only timing is its game ticks per block. Lower is faster, as for any timing.
    """
    if candidate.pace is not None:
        return (float(candidate.pace),)
    reduced = reduce_timing_variants(candidate.timing_variants).timing
    if reduced is None:
        return None
    return (reduced.values + (None,) * len(methods))[: len(methods)]


@dataclass(slots=True)
class RecordContest:
    """The candidates still level on every metric compared so far, and the gaps found on the way."""

    active: list[Candidate]
    gaps: list[MissingFact] = field(default_factory=list)
    report_shared_gaps: bool = True

    def keep_best[T: (float, datetime)](self, name: RecordFact, value: Callable[[Candidate], T | None]) -> None:
        """Keep the candidates with the lowest known value; unknown values lose but leave gaps."""
        known = [(candidate, metric) for candidate in self.active if (metric := value(candidate)) is not None]
        if not known:
            if self.report_shared_gaps and len(self.active) > 1:
                self.gaps.extend(MissingFact(candidate.entrant_id, name) for candidate in self.active)
            return
        self.gaps.extend(MissingFact(c.entrant_id, name) for c in self.active if value(c) is None)
        best = min(metric for _, metric in known)
        self.active = [candidate for candidate, metric in known if metric == best]

    def keep_fastest(self, timings: Mapping[int, tuple[float | None, ...]], methods: Sequence[str]) -> None:
        """Compare pre-reduced timings in priority order, retaining the fastest candidates."""
        self.active = [c for c in self.active if c.entrant_id in timings]
        for index, method in enumerate(methods):
            self.keep_best(RecordFact(method), lambda c, index=index: timings[c.entrant_id][index])

    def finish(self) -> Ranking:
        """Award the record to the earliest completion; later completions are tied."""
        if not self.active:
            return Ranking()
        level = self.active
        self.keep_best(RecordFact.COMPLETION_AT, lambda candidate: candidate.completion_at)
        holders = {candidate.entrant_id for candidate in self.active}
        tied = (c.entrant_id for c in level if c.entrant_id not in holders and c.completion_at is not None)
        return Ranking(
            holder_ids=tuple(sorted(holders)),
            tied_ids=tuple(sorted(tied)),
            gaps=tuple(sorted(dict.fromkeys(self.gaps), key=lambda gap: (gap.build_id, gap.field))),
        )
