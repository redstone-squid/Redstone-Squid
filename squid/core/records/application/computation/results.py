"""Computed titles of one category, before they are published."""

from dataclasses import dataclass, replace
from datetime import datetime
from typing import Self

from squid.core.records.application.candidates import CandidateTag
from squid.core.records.domain import Candidate, FormattedTitle, RecordCriterion, RecordResolution
from squid.core.records.domain.categories import CategoryIdentity
from squid.core.records.domain.door_evidence import DoorRecordEvidence
from squid.core.records.domain.frontier import FrontierPeriod, FrontierResolution
from squid.core.records.domain.models import MaterializationSource


@dataclass(frozen=True, slots=True)
class CategoryCandidates:
    """Candidates and presentation facts for one category."""

    identity: CategoryIdentity
    tags: tuple[CandidateTag, ...]
    category_text: FormattedTitle
    candidates: tuple[Candidate, ...]
    dimensions: tuple[int, ...]
    """Door opening axes or an extender's length, empty for a variable size."""
    source: MaterializationSource = MaterializationSource.EAGER


@dataclass(frozen=True, slots=True)
class FrontierEntrant:
    """A configuration with a measured volume or ranked timing."""

    build_id: int
    volume: int | None
    timings: tuple[int | None, ...]
    branch_index: int | None
    parameters: tuple[tuple[str, int], ...]
    completion_at: datetime | None


@dataclass(frozen=True, slots=True)
class ComputedRecordResult:
    """One record definition and its calculated outcome."""

    criterion: RecordCriterion
    version_id: int | None
    category: CategoryCandidates
    title: FormattedTitle
    resolution: RecordResolution
    history: tuple[HolderHistoryEntry, ...] = ()
    history_complete: bool = True
    door_evidence: DoorRecordEvidence | None = None
    frontier: FrontierResolution | None = None
    frontier_configurations: FrontierResolution | None = None
    frontier_history: tuple[FrontierPeriod, ...] = ()
    frontier_candidates: tuple[FrontierEntrant, ...] = ()

    def at_version(self, version_id: int | None) -> Self:
        """The same result for another version scope whose eligible builds are identical."""
        if version_id == self.version_id:
            return self
        evidence = self.door_evidence
        if evidence is not None:
            evidence = evidence.model_copy(update={"evaluation": replace(evidence.evaluation, version_id=version_id)})
        return replace(self, version_id=version_id, door_evidence=evidence)


@dataclass(frozen=True, slots=True)
class HolderHistoryEntry:
    """A reconstructed period in which one or more builds held a record."""

    build_ids: tuple[int, ...]
    held_from: datetime
    held_until: datetime | None
