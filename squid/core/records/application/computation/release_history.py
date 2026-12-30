"""Share each population's results and holder periods across compatible releases."""

import json
from collections import defaultdict
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field, replace
from datetime import datetime
from itertools import pairwise

from squid.core.records.application.computation.results import ComputedRecordResult
from squid.core.records.application.measurements import metric_snapshot
from squid.core.records.application.results import RecordHolder, RecordOutcome
from squid.core.records.domain.categories import CategoryIdentity
from squid.core.records.domain.frontier import FrontierPoint, FrontierResolution, volume_rank
from squid.core.records.domain.models import RecordCriterion
from squid.core.versions.domain import Edition


@dataclass(frozen=True, slots=True)
class ReleasePeriod:
    category: CategoryIdentity
    criterion: RecordCriterion
    held_from: datetime | None
    held_until: datetime | None
    releases: tuple[tuple[int, int], ...] | None
    """Half-open runs of actual version IDs in this edition, or None for all-time."""
    outcome: RecordOutcome
    current: bool

    @property
    def edition(self) -> Edition:
        return self.category.edition


@dataclass(slots=True)
class _Coverage:
    outcome: RecordOutcome
    current_releases: set[int] = field(default_factory=set)
    # Entering and leaving an outcome both toggle these releases at the boundary,
    # so a population that keeps the outcome across a boundary leaves it unchanged.
    boundaries: dict[datetime, set[int]] = field(default_factory=lambda: defaultdict(set))

    def periods(self, category: CategoryIdentity, criterion: RecordCriterion) -> Iterable[ReleasePeriod]:
        releases: set[int] = set()
        start = None
        for date, changes in sorted(self.boundaries.items()):
            if releases:
                yield ReleasePeriod(category, criterion, start, date, _runs(releases), self.outcome, current=False)
            releases.symmetric_difference_update(changes)
            start = date
        if releases:
            yield ReleasePeriod(category, criterion, start, None, _runs(releases), self.outcome, current=False)
        if self.current_releases:
            yield ReleasePeriod(
                category, criterion, None, None, _runs(self.current_releases), self.outcome, current=True
            )


@dataclass(slots=True)
class ReleaseHistory:
    """Merge the results of each population into periods shared across releases.

    Every population ranks a category once. Identical outcomes at different releases
    share a period, so a title usually needs one row for all of its releases.
    All-time periods are kept apart, with null releases.
    """

    _titles: dict[tuple[CategoryIdentity, RecordCriterion], dict[str, _Coverage]] = field(
        default_factory=lambda: defaultdict(dict)
    )
    _all_time: list[ReleasePeriod] = field(default_factory=list)

    def add(self, releases: frozenset[int] | None, record: ComputedRecordResult) -> None:
        """Add a population's result and its reconstructed holder periods."""
        category = record.category.identity
        if releases is None:
            self._all_time.append(
                ReleasePeriod(category, record.criterion, None, None, None, self._current(record), current=True)
            )
            self._all_time.extend(
                ReleasePeriod(category, record.criterion, start, end, None, outcome, current=False)
                for start, end, outcome in self._past(record)
            )
            return
        outcomes = self._titles[category, record.criterion]

        def coverage(outcome: RecordOutcome) -> _Coverage:
            key = json.dumps(outcome.payload(), sort_keys=True, separators=(",", ":"))
            return outcomes.setdefault(key, _Coverage(outcome))

        coverage(self._current(record)).current_releases.update(releases)
        for held_from, held_until, outcome in self._past(record):
            boundaries = coverage(outcome).boundaries
            boundaries[held_from] ^= releases
            if held_until is not None:
                boundaries[held_until] ^= releases

    def periods(self) -> tuple[ReleasePeriod, ...]:
        return (
            *self._all_time,
            *(
                period
                for (category, criterion), outcomes in self._titles.items()
                for coverage in outcomes.values()
                for period in coverage.periods(category, criterion)
            ),
        )

    @staticmethod
    def _current(record: ComputedRecordResult) -> RecordOutcome:
        candidates = {candidate.build_id: candidate for candidate in record.category.candidates}
        resolution = record.resolution
        return RecordOutcome(
            tuple(RecordHolder(id_, metric_snapshot(record, candidates[id_])) for id_ in resolution.holder_ids),
            resolution.tied_ids,
            resolution.gaps,
            record.history_complete,
            replace(record.frontier, gaps=()) if record.frontier is not None else None,
        )

    @staticmethod
    def _past(record: ComputedRecordResult) -> Iterator[tuple[datetime, datetime | None, RecordOutcome]]:
        """Yield each dated holder period with the outcome it implies."""
        if record.frontier is not None:
            # Frontier history dates each point. Slice it where any point starts or ends.
            history = record.history
            dates = sorted({p.held_from for p in history} | {p.held_until for p in history if p.held_until})
            for start, end in pairwise((*dates, None)):
                assert start is not None
                active = sorted(
                    (
                        (p.performance, p.build_ids)
                        for p in history
                        if p.performance is not None
                        and p.held_from <= start
                        and (p.held_until is None or p.held_until > start)
                    ),
                    key=lambda held: volume_rank(held[0].volume),
                )
                if active:
                    holders = sorted({id_ for _, build_ids in active for id_ in build_ids})
                    yield (
                        start,
                        end,
                        RecordOutcome(
                            tuple(RecordHolder(id_, {}) for id_ in holders),
                            frontier=FrontierResolution(
                                tuple(FrontierPoint(p.volume, p.timings, build_ids, ()) for p, build_ids in active)
                            ),
                        ),
                    )
            return
        candidates = {candidate.build_id: candidate for candidate in record.category.candidates}
        for period in record.history:
            holders = tuple(
                RecordHolder(id_, metric_snapshot(record, candidates[id_], configuration_ids=period.configuration_ids))
                for id_ in period.build_ids
            )
            yield period.held_from, period.held_until, RecordOutcome(holders)


def _runs(ids: set[int]) -> tuple[tuple[int, int], ...]:
    runs: list[tuple[int, int]] = []
    for value in sorted(ids):
        if runs and runs[-1][1] == value:
            runs[-1] = (runs[-1][0], value + 1)
        else:
            runs.append((value, value + 1))
    return tuple(runs)
