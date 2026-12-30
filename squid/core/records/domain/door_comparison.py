"""Comparing door configurations at one opening."""

from dataclasses import dataclass
from datetime import datetime

from squid.core.builds.domain.expansion_evaluation import DoorConfiguration
from squid.core.records.domain import Candidate, Ranking, RecordCriterion, TimingVariant
from squid.core.records.domain.frontier import Frontier


@dataclass(frozen=True, slots=True, kw_only=True)
class EnteredConfiguration(DoorConfiguration):
    """A build's configuration entered in a comparison. Only those with supported membership compete.

    `id` is local to the comparison. `completion_at` applies only to this configuration and opening.
    """

    id: int
    build_id: int
    completion_at: datetime | None = None
    minimum_volume: int | None = None

    def as_candidate(self) -> Candidate:
        return Candidate(
            self.build_id,
            configuration_id=self.id,
            completion_at=self.completion_at,
            fixed_volume=self.volume,
            minimum_volume=self.minimum_volume,
            timing_variants=tuple(TimingVariant(values) for values in self.timing_variants),
        )


@dataclass(frozen=True, slots=True)
class DoorComparison:
    """The doors entered at one opening, and which of them hold a record there.

    `ranking` names builds. `holder_configuration_ids` names the configurations that won,
    which can be several of one build.
    """

    opening: tuple[int, int, int]
    criterion: RecordCriterion
    version_id: int | None
    evaluated_at: datetime
    ranking: Ranking
    holder_configuration_ids: tuple[int, ...]
    configurations: tuple[EnteredConfiguration, ...]
    frontier_configurations: Frontier | None = None
