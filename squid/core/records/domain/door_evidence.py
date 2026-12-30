"""Concrete door evaluations and the source facts retained with published results."""

from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Literal

from pydantic import AliasChoices, BaseModel, ConfigDict, Field

from squid.core.builds.domain.expansion import DoorParameterization
from squid.core.builds.domain.expansion_evaluation import ExpansionDiagnostic, PointStatus
from squid.core.records.domain import Ranking, RecordCriterion, TimingVariant
from squid.core.records.domain.frontier import Frontier
from squid.core.records.domain.models import ConfigurationCandidate


@dataclass(frozen=True, slots=True)
class LiveDoorConfiguration:
    """A fixed build or one family branch; metrics use blocks and game ticks.

    ID is local to this response. A null branch index represents a fixed build
    or a whole family without usable branches; the latter has unmapped membership
    and diagnostics. Only configurations with supported membership compete.
    A family date applies only to the documented branch and opening.
    """

    id: int
    build_id: int
    branch_index: int | None
    membership: PointStatus
    parameters: tuple[tuple[str, int], ...] = ()
    volume: int | None = None
    timing_variants: tuple[tuple[int | None, ...], ...] = ()
    completion_at: datetime | None = None
    diagnostics: tuple[ExpansionDiagnostic, ...] = ()
    minimum_volume: int | None = None

    def as_candidate(self) -> ConfigurationCandidate:
        return ConfigurationCandidate(
            self.build_id,
            configuration_id=self.id,
            completion_at=self.completion_at,
            fixed_volume=self.volume,
            minimum_volume=self.minimum_volume,
            timing_variants=tuple(TimingVariant(values) for values in self.timing_variants),
        )


@dataclass(frozen=True, slots=True)
class LiveDoorRecord:
    """A concrete evaluation whose configuration IDs are local to this result.

    Ranking IDs identify builds. Configuration IDs identify the alternatives
    selected by the resolver; several alternatives of one build can hold together.
    Configurations with uncertain membership remain in the evidence but do not compete.
    """

    opening: tuple[int, int, int]
    criterion: Annotated[RecordCriterion, Field(validation_alias=AliasChoices("criterion", "base_title"))]
    version_id: int | None
    evaluated_at: datetime
    ranking: Annotated[Ranking, Field(validation_alias=AliasChoices("ranking", "resolution"))]
    holder_configuration_ids: tuple[int, ...]
    configurations: tuple[LiveDoorConfiguration, ...]
    frontier_configurations: Frontier | None = None


class DoorParameterizationSource(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    build_id: int
    parameterization: DoorParameterization = Field(validation_alias=AliasChoices("parameterization", "expansion"))


class DoorRecordEvidence(BaseModel):
    """The evaluated configurations and source documents used by one published title."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    schema_version: Literal[1] = 1
    calculator_version: Literal["door-point-1", "door-point-2", "door-point-3", "door-point-4"] = "door-point-4"
    evaluation: LiveDoorRecord
    sources: tuple[DoorParameterizationSource, ...]
