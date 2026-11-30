"""Detached result of comparing a door competition across opening sizes."""

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime

from squid.core.records.application.competition_publications import DoorCompetition
from squid.core.records.application.door_regions import DoorRegionResult, analyze_door_regions
from squid.core.records.application.models import CandidateBuild
from squid.core.records.application.range_snapshots import RangeSource
from squid.core.records.application.restrictions import (
    matching_restrictions,
    observed_thresholds,
    restriction_choice_groups,
    restriction_combinations,
    restriction_values,
)
from squid.core.records.application.snapshots import RecordSnapshot
from squid.core.records.domain import VersionScope
from squid.core.versions.domain import Edition


@dataclass(frozen=True, slots=True)
class ComputedDoorCompetition:
    competition: DoorCompetition
    version_id: int | None
    captured_at: datetime
    sources: tuple[RangeSource, ...]
    result: DoorRegionResult


def compute_door_competitions(
    snapshot: RecordSnapshot, edition: Edition, *, category_limit: int
) -> tuple[ComputedDoorCompetition, ...]:
    """Discover family competitions and compare every eligible fixed door and family.

    A previously published competition can still have fixed winners after its last
    family leaves. Keep comparing those doors until there are no candidates.
    """
    computations: list[ComputedDoorCompetition] = []
    for version_id in snapshot.version_ids:
        scope = VersionScope.ALL_TIME if version_id is None else VersionScope.UP_TO_DATE
        competitions = {
            competition.key: competition
            for competition in snapshot.prior.door_competitions
            if competition.scope == scope
        }
        sources = tuple(s for s in snapshot.sources if version_id is None or version_id in s.version_ids)
        if not competitions and not any(s.expansion is not None for s in sources):
            continue
        thresholds = observed_thresholds(sources)
        groups: dict[tuple[str, frozenset[int]], list[CandidateBuild]] = defaultdict(list)
        tags = {s.candidate.build_id: {tag.id: tag for tag in s.restrictions} for s in sources}
        for source in sources:
            if source.door is None:
                continue
            orientation = source.door.orientation
            if orientation not in ("Door", "Trapdoor", "Skydoor"):
                continue
            type_ids = frozenset(tag.id for tag in source.types)
            groups[orientation, type_ids].append(source)
            if source.expansion is None:
                continue
            choices = restriction_choice_groups(source, thresholds)
            for restrictions in restriction_combinations(choices, max_size=category_limit):
                competition = DoorCompetition.model_validate(
                    {
                        "edition": edition,
                        "scope": scope,
                        "orientation": orientation,
                        "type_ids": type_ids,
                        "restriction_ids": frozenset(tag.id for tag in restrictions),
                        "restriction_values": restriction_values(restrictions),
                    }
                )
                competitions[competition.key] = competition

        # Different restriction combinations often have exactly the same entrants.
        # Reuse the proof and immutable evidence within this edition/version snapshot.
        analyzed: dict[tuple[int, ...], tuple[DoorRegionResult, tuple[RangeSource, ...]]] = {}
        for key in sorted(competitions):
            competition = competitions[key]
            values = {tag: (op, value) for tag, op, value in competition.restriction_values}
            entrants = tuple(
                source
                for source in groups.get((competition.orientation, competition.type_ids), ())
                if matching_restrictions(tags[source.candidate.build_id], competition.restriction_ids, values)
                is not None
            )
            if not entrants:
                continue
            ordered = sorted(entrants, key=lambda s: s.candidate.build_id)
            ids = tuple(s.candidate.build_id for s in ordered)
            if ids not in analyzed:
                analyzed[ids] = analyze_door_regions(ordered), tuple(RangeSource.from_candidate(s) for s in ordered)
            result, evidence = analyzed[ids]
            computations.append(
                ComputedDoorCompetition(competition, version_id, snapshot.captured_at, evidence, result)
            )
    return tuple(computations)
