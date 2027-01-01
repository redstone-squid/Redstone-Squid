"""Computed titles of one category, before they are published."""

from dataclasses import dataclass, replace
from typing import Self

from squid.core.records.application.candidates import CandidateBuild, CandidateTag
from squid.core.records.domain import Candidate, FormattedTitle, Ranking, RecordCriterion
from squid.core.records.domain.categories import CategoryIdentity
from squid.core.records.domain.door_comparison import DoorComparison
from squid.core.records.domain.frontier import Frontier, HolderPeriod
from squid.core.records.domain.rules import record_criteria


@dataclass(frozen=True, slots=True)
class CategoryCandidates:
    """Candidates and presentation facts for one category."""

    identity: CategoryIdentity
    tags: tuple[CandidateTag, ...]
    category_text: FormattedTitle
    builds: tuple[CandidateBuild, ...]
    dimensions: tuple[int, ...]
    """Door opening axes or an extender's length, empty for a variable size."""
    requested: bool = False
    """Whether someone looked the category up, rather than it being generated from the builds' restrictions."""

    @property
    def candidates(self) -> tuple[Candidate, ...]:
        return tuple(build.candidate for build in self.builds)

    @property
    def per_tile(self) -> bool:
        """Whether it compares tileable doors by one tile."""
        return any(tag.per_tile for tag in self.tags)

    @property
    def criteria(self) -> tuple[RecordCriterion, ...]:
        return (RecordCriterion.SMALLEST,) if self.per_tile else record_criteria(self.identity.kind)


@dataclass(frozen=True, slots=True)
class ComputedRecordResult:
    """One record definition and its calculated outcome."""

    criterion: RecordCriterion
    version_id: int | None
    category: CategoryCandidates
    title: FormattedTitle
    ranking: Ranking
    history: tuple[HolderPeriod, ...] = ()
    history_complete: bool = True
    door: DoorComparison | None = None
    """The comparison of door configurations behind it, for a door at one size."""
    frontier: Frontier | None = None
    frontier_entrants: frozenset[int] = frozenset()
    """The builds measured well enough to compete for a frontier point."""

    def at_version(self, version_id: int | None) -> Self:
        """The same result for another version scope whose eligible builds are identical."""
        if version_id == self.version_id:
            return self
        door = None if self.door is None else replace(self.door, version_id=version_id)
        return replace(self, version_id=version_id, door=door)
