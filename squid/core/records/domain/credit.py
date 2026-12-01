"""Award entrant standings to the builds that supplied them."""

from collections.abc import Iterable
from dataclasses import replace
from operator import attrgetter

from squid.core.records.domain.frontier import FrontierResolution
from squid.core.records.domain.models import Candidate, CandidateGap, RecordResolution


class BuildCredit:
    def __init__(self, entrants: Iterable[Candidate]) -> None:
        self._owners = {entrant.entrant_id: entrant.build_id for entrant in entrants}

    def record(self, standings: RecordResolution) -> RecordResolution:
        """Collapse configurations of one build while retaining ties and decisive gaps."""
        owners = self._owners
        holders = tuple(sorted({owners[id] for id in standings.holder_ids}))
        gaps = dict.fromkeys(CandidateGap(owners[gap.build_id], gap.field) for gap in standings.gaps)
        ids = {*standings.holder_ids, *standings.tied_ids, *(gap.build_id for gap in standings.gaps)}
        if len({owners[id] for id in ids}) == len(ids):
            return RecordResolution(holders, tuple(sorted(owners[id] for id in standings.tied_ids)), tuple(gaps))
        # A gap between alternatives of the sole holder cannot change the winning build.
        if len(holders) == 1:
            gaps = {gap: None for gap in gaps if gap.build_id != holders[0]}
        excluded = {*holders, *(gap.build_id for gap in gaps)}
        tied = tuple(sorted({owners[id] for id in standings.tied_ids} - excluded))
        return RecordResolution(holders, tied, tuple(gaps))

    def frontier(self, standings: FrontierResolution) -> FrontierResolution:
        """Credit each speed-size point separately, then collect gaps across points."""
        points = []
        for point in standings.points:
            result = self.record(RecordResolution(point.holder_ids, point.tied_ids))
            points.append(replace(point, holder_ids=result.holder_ids, tied_ids=result.tied_ids))
        gaps = {CandidateGap(self._owners[gap.build_id], gap.field) for gap in standings.gaps}
        return FrontierResolution(tuple(points), tuple(sorted(gaps, key=attrgetter("build_id", "field"))))
