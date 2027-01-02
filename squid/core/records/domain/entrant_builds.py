"""Award entrant results to the builds that supplied them."""

from collections.abc import Iterable
from dataclasses import replace
from operator import attrgetter

from squid.core.records.domain.frontier import Frontier
from squid.core.records.domain.models import Candidate, MissingFact, Ranking


class EntrantBuilds:
    """Map entrants, which can be configurations of one build, to the builds that hold the result."""

    def __init__(self, entrants: Iterable[Candidate]) -> None:
        self._owners = {entrant.entrant_id: entrant.build_id for entrant in entrants}

    def record(self, results: Ranking) -> Ranking:
        """Collapse configurations of one build while retaining ties and decisive gaps."""
        owners = self._owners
        holders = tuple(sorted({owners[id] for id in results.holder_ids}))
        gaps = dict.fromkeys(MissingFact(owners[gap.build_id], gap.field) for gap in results.gaps)
        # Missing values shared with another build can still change the winner.
        # Ignore only gaps between configurations of the sole holder.
        if len(holders) == 1:
            other_fields = {gap.field for gap in gaps if gap.build_id != holders[0]}
            gaps = {gap: None for gap in gaps if gap.field in other_fields}
        tied = tuple(sorted({owners[id] for id in results.tied_ids}.difference(holders)))
        return Ranking(holders, tied, tuple(gaps))

    def frontier(self, results: Frontier) -> Frontier:
        """Credit each speed-size point separately, then collect gaps across points."""
        points = []
        for point in results.points:
            result = self.record(Ranking(point.holder_ids, point.tied_ids))
            points.append(replace(point, holder_ids=result.holder_ids, tied_ids=result.tied_ids))
        gaps = {MissingFact(self._owners[gap.build_id], gap.field) for gap in results.gaps}
        return Frontier(tuple(points), tuple(sorted(gaps, key=attrgetter("build_id", "field"))))
