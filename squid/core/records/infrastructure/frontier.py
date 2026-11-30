"""Saved frontier points and the eligible performances used to recognize restorations."""

from collections import defaultdict
from dataclasses import dataclass, replace
from datetime import datetime

from pydantic import TypeAdapter

from squid.core.records.application.models import ComputedRecordResult, FrontierEntrant, HolderHistoryEntry
from squid.core.records.domain.frontier import FrontierPeriod, FrontierResolution


@dataclass(frozen=True, slots=True)
class FrontierPublication:
    standings: FrontierResolution
    configurations: FrontierResolution | None
    entrants: tuple[FrontierEntrant, ...]

    @classmethod
    def from_record(cls, computed: ComputedRecordResult) -> FrontierPublication | None:
        if computed.frontier is None:
            return None
        return cls(computed.frontier, computed.frontier_configurations, computed.frontier_candidates)

    def ledger(self) -> FrontierPublication:
        """Keep attribution and durable branch identities for the points actually published."""
        awarded = {
            (build_id, point.volume, point.timings)
            for point in self.standings.points
            for build_id in (*point.holder_ids, *point.tied_ids)
        }
        entrants = tuple(e for e in self.entrants if (e.build_id, e.volume, e.timings) in awarded)
        return FrontierPublication(replace(self.standings, gaps=()), None, entrants)


FRONTIER = TypeAdapter(FrontierPublication)
FRONTIER_HISTORY = TypeAdapter(tuple[FrontierPeriod, ...])


def build_frontier_history(periods: tuple[FrontierPeriod, ...]) -> tuple[HolderHistoryEntry, ...]:
    """Union a build's overlapping point periods for its catalogue record history."""
    intervals: dict[int, list[tuple[datetime, datetime | None]]] = defaultdict(list)
    for period in periods:
        for build_id in period.holder_ids:
            intervals[build_id].append((period.held_from, period.held_until))
    history: list[HolderHistoryEntry] = []
    for build_id, spans in sorted(intervals.items()):
        spans.sort(key=lambda span: span[0])
        start, end = spans[0]
        for since, until in spans[1:]:
            if end is None:
                break
            if end < since:
                history.append(HolderHistoryEntry((build_id,), start, end))
                start, end = since, until
            else:
                end = None if until is None else max(end, until)
        history.append(HolderHistoryEntry((build_id,), start, end))
    return tuple(history)
