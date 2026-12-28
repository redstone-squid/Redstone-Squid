"""Computed titles of one category, before they are published."""

from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Self, override

from squid.core.records.application.candidates import CandidateBuild, CandidateTag
from squid.core.records.domain import Candidate, FormattedTitle, RecordCriterion, RecordResolution
from squid.core.records.domain.categories import CategoryIdentity
from squid.core.records.domain.door_evidence import DoorRecordEvidence
from squid.core.records.domain.frontier import FrontierPeriod, FrontierResolution
from squid.core.records.domain.models import MaterializationSource
from squid.core.records.domain.rules import record_criteria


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

    @property
    def per_tile(self) -> bool:
        """Whether it compares tileable doors by one tile."""
        return any(tag.per_tile for tag in self.tags)

    @property
    def criteria(self) -> tuple[RecordCriterion, ...]:
        return (RecordCriterion.SMALLEST,) if self.per_tile else record_criteria(self.identity.kind)


type CategoryMembers = Sequence[tuple[CandidateBuild, tuple[CandidateTag, ...]]]
"""The builds in one category, each with the restrictions it qualifies with."""


class CategoryTable(Mapping[CategoryIdentity, CategoryCandidates]):
    """A scope's categories, each built from its members when first read.

    A scope can have tens of thousands of categories while a batch ranks a few,
    and naming a category costs far more than finding its members.
    """

    def __init__(
        self,
        members: Mapping[CategoryIdentity, CategoryMembers],
        make: Callable[[CategoryMembers], CategoryCandidates],
    ) -> None:
        self._members = members
        self._make = make
        self._built: dict[CategoryIdentity, CategoryCandidates] = {}

    def add(self, category: CategoryCandidates) -> None:
        """Add or replace a category built elsewhere, such as a requested one."""
        self._built[category.identity] = category

    def build_ids(self, identity: CategoryIdentity) -> Iterator[int]:
        """The builds in `identity`, without building it."""
        if (built := self._built.get(identity)) is not None:
            return (candidate.build_id for candidate in built.candidates)
        return (source.candidate.build_id for source, _ in self._members[identity])

    @override
    def __getitem__(self, identity: CategoryIdentity) -> CategoryCandidates:
        if (built := self._built.get(identity)) is None:
            built = self._built[identity] = self._make(self._members[identity])
        return built

    @override
    def __contains__(self, identity: object) -> bool:
        return identity in self._members or identity in self._built

    @override
    def __iter__(self) -> Iterator[CategoryIdentity]:
        yield from self._members
        yield from (identity for identity in self._built if identity not in self._members)

    @override
    def __len__(self) -> int:
        return len(self._members.keys() | self._built.keys())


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
