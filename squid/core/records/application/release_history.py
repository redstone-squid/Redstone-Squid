"""Reconstruct release-specific standings and share periods across compatible releases."""

import json
from collections import defaultdict
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol

from squid.core.builds.domain.expansion_evaluation import PointStatus
from squid.core.errors import InvalidStateError
from squid.core.records.application.affected import ScopeCategories
from squid.core.records.application.door_categories import door_category_lookup
from squid.core.records.application.live import evaluate_door_record
from squid.core.records.application.measurements import fixed_metric_snapshot
from squid.core.records.application.models import CandidateBuild, CategoryCandidates
from squid.core.records.application.snapshots import RecordSnapshot
from squid.core.records.domain.comparison import ranked_timings
from squid.core.records.domain.frontier import resolve_frontier
from squid.core.records.domain.models import (
    DOOR_TIMING_METHODS,
    EXTENDER_TIMING_METHODS,
    BuildKind,
    Candidate,
    RecordCriterion,
)
from squid.core.records.domain.resolution import resolve_record
from squid.core.versions.domain import Edition
from squid_i18n import md_tr


class CategoryCalculator(Protocol):
    def scope_categories(
        self, snapshot: RecordSnapshot, version_id: int | None, edition: Edition
    ) -> ScopeCategories: ...


@dataclass(frozen=True, slots=True)
class ReleasePeriod:
    edition: Edition
    category_key: str
    criterion: RecordCriterion
    held_from: datetime | None
    held_until: datetime | None
    releases: tuple[tuple[int, int], ...]
    """Half-open runs of actual version IDs in this edition."""
    outcome: dict[str, object]
    current: bool


@dataclass(slots=True)
class _Coverage:
    outcome: dict[str, object]
    current_releases: set[int] = field(default_factory=set)
    # Entering and leaving an outcome both toggle these releases at the boundary.
    boundaries: dict[datetime, set[int]] = field(default_factory=lambda: defaultdict(set))

    def periods(self, edition: Edition, key: str, criterion: RecordCriterion) -> Iterable[ReleasePeriod]:
        releases: set[int] = set()
        start = None
        for date, changes in sorted(self.boundaries.items()):
            if releases:
                yield ReleasePeriod(edition, key, criterion, start, date, _runs(releases), self.outcome, current=False)
            releases.symmetric_difference_update(changes)
            start = date
        if releases:
            yield ReleasePeriod(edition, key, criterion, start, None, _runs(releases), self.outcome, current=False)
        if self.current_releases:
            yield ReleasePeriod(
                edition, key, criterion, None, None, _runs(self.current_releases), self.outcome, current=True
            )


def _runs(ids: set[int]) -> tuple[tuple[int, int], ...]:
    runs: list[tuple[int, int]] = []
    for value in sorted(ids):
        if runs and runs[-1][1] == value:
            runs[-1] = (runs[-1][0], value + 1)
        else:
            runs.append((value, value + 1))
    return tuple(runs)


def compute_release_periods(snapshot: RecordSnapshot, calculator: CategoryCalculator) -> tuple[ReleasePeriod, ...]:
    """Evaluate each distinct eligible population once, including disjoint release runs."""
    periods: list[ReleasePeriod] = []
    editions: tuple[Edition, ...] = ("Java", "Bedrock")
    for edition in editions:
        scoped = snapshot.for_edition(edition)
        populations: dict[int, list[int]] = defaultdict(list)
        for source in scoped.sources:
            for version in source.version_ids:
                if (version in snapshot.bedrock_version_ids) == (edition == "Bedrock"):
                    populations[version].append(source.candidate.build_id)
        by_population: dict[tuple[int, ...], set[int]] = defaultdict(set)
        for version, ids in populations.items():
            by_population[tuple(ids)].add(version)
        titles: dict[tuple[str, RecordCriterion], dict[str, _Coverage]] = defaultdict(dict)
        for releases in by_population.values():
            version = min(releases)
            categories = calculator.scope_categories(scoped, version, edition).categories
            sources = {s.candidate.build_id: s for s in scoped.sources if version in s.version_ids}
            for key, category in categories.items():
                entrants = _Entrants.from_category(category, sources, scoped, version)
                for criterion in record_criteria(snapshot.kind):
                    if criterion is RecordCriterion.FRONTIER and not category.dimensions:
                        continue
                    entrants.accumulate(criterion, releases, titles[key, criterion])
        for (key, criterion), outcomes in sorted(titles.items()):
            for coverage in outcomes.values():
                periods.extend(coverage.periods(edition, key, criterion))
    return tuple(periods)


@dataclass(slots=True)
class _Entrants:
    candidates: tuple[Candidate, ...]
    build_id: Callable[[int], int]
    methods: tuple[str, ...]
    complete: bool
    frontier_complete: bool

    @classmethod
    def from_category(
        cls, category: CategoryCandidates, sources: dict[int, CandidateBuild], snapshot: RecordSnapshot, version: int
    ) -> _Entrants:
        methods = timing_methods(snapshot.kind)
        query = door_category_lookup(category.identity, version_id=version)
        membership_known = True
        if query is None:
            candidates = category.candidates

            def build_id(i: int) -> int:
                return i
        else:
            configurations = evaluate_door_record(
                query, [sources[c.build_id] for c in category.candidates], evaluated_at=snapshot.captured_at
            ).configurations
            candidates = tuple(c.as_candidate() for c in configurations if c.membership is PointStatus.SUPPORTED)
            membership_known = all(c.membership is not PointStatus.UNRESOLVED for c in configurations)

            def build_id(i: int) -> int:
                return configurations[i].build_id

        complete = membership_known and all(c.completion_at is not None for c in candidates)
        frontier_complete = membership_known and all(
            c.completion_at is not None
            for c in candidates
            if c.fixed_volume is not None and ranked_timings(c, methods) is not None
        )
        return cls(candidates, build_id, methods, complete, frontier_complete)

    def accumulate(self, criterion: RecordCriterion, releases: set[int], coverage: dict[str, _Coverage]) -> None:
        dated: dict[datetime, list[Candidate]] = defaultdict(list)
        for candidate in self.candidates:
            if candidate.completion_at is not None:
                dated[candidate.completion_at].append(candidate)
        active: list[Candidate] = []
        previous = None
        for date, completed in sorted(dated.items()):
            active.extend(completed)
            period = self.resolve(criterion, active, coverage)
            if period is not previous:
                if previous is not None:
                    previous.boundaries[date].update(releases)
                if period is not None:
                    period.boundaries[date].update(releases)
                previous = period

        # Undated competitors participate today but have no defensible start date.
        current = (
            previous if len(active) == len(self.candidates) else self.resolve(criterion, self.candidates, coverage)
        )
        if current is not None:
            current.current_releases.update(releases)

    def resolve(
        self, criterion: RecordCriterion, candidates: Sequence[Candidate], coverage: dict[str, _Coverage]
    ) -> _Coverage | None:
        frontier = resolve_frontier(candidates, self.methods) if criterion is RecordCriterion.FRONTIER else None
        resolution = (
            frontier.as_record() if frontier is not None else resolve_record(criterion, candidates, self.methods)
        )
        if not resolution:
            return None
        points = frontier.by_build(self.build_id) if frontier is not None else None
        builds = points.as_record() if points is not None else resolution.by_build(self.build_id)
        holders = set(resolution.holder_ids)
        metrics: dict[int, list[dict[str, object]]] = defaultdict(list)
        for candidate in candidates:
            if candidate.build_id in holders:
                measurements = metrics[self.build_id(candidate.build_id)]
                measurement = fixed_metric_snapshot(criterion, candidate)
                if measurement not in measurements:
                    measurements.append(measurement)
        result: dict[str, object] = {
            "holders": [{"build_id": build, "measurements": metrics[build]} for build in builds.holder_ids],
            "ties": list(builds.tied_ids),
            "gaps": sorted((gap.build_id, gap.field.value) for gap in builds.gaps),
            "history_complete": self.frontier_complete if points is not None else self.complete,
        }
        if points is not None:
            result["points"] = [
                {"volume": p.volume, "timings": p.timings, "holders": p.holder_ids, "ties": p.tied_ids}
                for p in points.points
            ]
        key = json.dumps(result, sort_keys=True, separators=(",", ":"))
        return coverage.setdefault(key, _Coverage(result))


def timing_methods(kind: BuildKind) -> tuple[str, ...]:
    if kind is BuildKind.DOOR:
        return tuple(DOOR_TIMING_METHODS)
    if kind is BuildKind.EXTENDER:
        return tuple(EXTENDER_TIMING_METHODS)
    kind_name = kind.value
    raise InvalidStateError(
        md_tr(
            t"records-fastest-records-unsupported = Fastest records are not supported for {kind_name}.",
        )
    )


def record_criteria(kind: BuildKind) -> tuple[RecordCriterion, ...]:
    shared = (
        RecordCriterion.FASTEST,
        RecordCriterion.SMALLEST,
        RecordCriterion.FASTEST_SMALLEST,
        RecordCriterion.SMALLEST_FASTEST,
        RecordCriterion.FRONTIER,
    )
    if kind is BuildKind.DOOR:
        return (RecordCriterion.FIRST, *shared)
    if kind is BuildKind.EXTENDER:
        return shared
    kind_name = kind.value
    raise InvalidStateError(md_tr(t"records-records-not-supported = Records are not supported for {kind_name}."))
