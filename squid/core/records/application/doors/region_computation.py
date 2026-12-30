"""Detached result of comparing a door record across opening sizes."""

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime

from squid.core.builds.domain import STORED_DOOR_ORIENTATIONS
from squid.core.records.application.candidates import CandidateBuild
from squid.core.records.application.computation.progress import record_rebuild_checkpoint
from squid.core.records.application.computation.snapshots import RecordSnapshot
from squid.core.records.application.doors.lines import DoorSource
from squid.core.records.application.doors.live import DoorRecordQuery
from squid.core.records.application.doors.opening_regions import DoorRegionResult, analyze_door_regions
from squid.core.records.application.doors.spans import ComputedMultiSizeRecord, SpanAnalysis, analyze_spans
from squid.core.records.application.restrictions import (
    observed_thresholds,
    restriction_choice_groups,
    restriction_combinations,
    restriction_values,
)
from squid.core.records.domain import RecordVersionShortcut, TitleFormatter
from squid.core.versions.domain import Edition


@dataclass(frozen=True, slots=True)
class ComputedDoorRegions:
    query: DoorRecordQuery
    version_id: int | None
    captured_at: datetime
    sources: tuple[DoorSource, ...]
    result: DoorRegionResult
    spans: tuple[ComputedMultiSizeRecord, ...] = ()


def compute_door_regions(
    snapshot: RecordSnapshot, edition: Edition, *, category_limit: int, formatter: TitleFormatter
) -> tuple[ComputedDoorRegions, ...]:
    """Discover queries for expandable doors and compare every eligible fixed door and family.

    A previously published query can still have fixed winners after its last
    family leaves. Keep comparing those doors until there are no candidates.
    """
    computations: list[ComputedDoorRegions] = []
    pin = snapshot.bedrock_pin if edition == "Bedrock" else snapshot.java_pin
    for version_id in (None,) if pin is None else (None, pin):
        scope = RecordVersionShortcut.ALL_TIME if version_id is None else RecordVersionShortcut.UP_TO_DATE
        queries = {query.key: query for query in snapshot.prior.region_queries if query.scope == scope}
        sources = tuple(s for s in snapshot.sources if version_id is None or version_id in s.version_ids)
        if not queries and not any(s.formulas is not None for s in sources):
            continue
        thresholds = observed_thresholds(sources)
        groups: dict[tuple[str, frozenset[int]], list[CandidateBuild]] = defaultdict(list)
        for source in sources:
            if source.door is None:
                continue
            orientation = source.door.orientation
            if orientation not in STORED_DOOR_ORIENTATIONS:
                continue
            pattern_ids = frozenset(tag.id for tag in source.types)
            groups[orientation, pattern_ids].append(source)
            if source.formulas is None:
                continue
            choices = restriction_choice_groups(source, thresholds)
            for restrictions in restriction_combinations(choices, max_size=category_limit):
                query = DoorRecordQuery.model_validate(
                    {
                        "edition": edition,
                        "scope": scope,
                        "orientation": orientation,
                        "pattern_ids": pattern_ids,
                        "restriction_ids": frozenset(tag.id for tag in restrictions),
                        "restriction_values": restriction_values(restrictions),
                    }
                )
                queries[query.key] = query

        # Different restriction combinations often have exactly the same entrants.
        # Reuse the proof and immutable evidence within this edition/version snapshot.
        analyzed: dict[tuple[int, ...], tuple[DoorRegionResult, tuple[DoorSource, ...], tuple[SpanAnalysis, ...]]] = {}
        for key in sorted(queries):
            record_rebuild_checkpoint("computing door regions")
            query = queries[key]
            entrants = query.matching_sources(groups.get((query.orientation, query.pattern_ids), ()), version_id)
            if not entrants:
                continue
            ordered = sorted(entrants, key=lambda s: s.candidate.build_id)
            ids = tuple(s.candidate.build_id for s in ordered)
            if ids not in analyzed:
                everywhere = analyze_door_regions(ordered)
                evidence = tuple(DoorSource.from_candidate(s) for s in ordered)
                analyzed[ids] = everywhere, evidence, analyze_spans(ordered, everywhere)
            result, evidence, analyses = analyzed[ids]
            spans = tuple(ComputedMultiSizeRecord.name(analysis, query, ordered[0], formatter) for analysis in analyses)
            computations.append(ComputedDoorRegions(query, version_id, snapshot.captured_at, evidence, result, spans))
    return tuple(computations)
