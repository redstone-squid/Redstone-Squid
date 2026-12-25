"""Persistence boundaries for range snapshots and publication."""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol
from uuid import UUID

from whenever import TimeDelta

from squid.core.door_ranges.application.analysis import DoorRangeQuery, RangeLabels
from squid.core.door_ranges.application.snapshots import (
    RangeAttempt,
    RangePublication,
    RangeRegistration,
    RangeSnapshotDocument,
)
from squid.core.pagination import Page, PageSelector
from squid.core.records.application.candidates import CandidateBuild
from squid.core.records.application.doors.lines import DoorLineAnalysis
from squid.core.records.application.doors.live import DoorRecordCategory
from squid.core.records.application.ports import DoorCandidateReader, RecordSettingsRepository
from squid.core.unit_of_work import UnitOfWork

KEPT_INACTIVE_RUNS = 10
"""How many settled runs each query keeps besides its active one."""

ABANDONED_AFTER = TimeDelta(hours=24)
"""When an unfinished run counts as settled. Analysis takes seconds, so its process has stopped."""


@dataclass(frozen=True, slots=True)
class RangeListFilters:
    """Match any value within a field and every populated field."""

    orientations: tuple[str, ...] = ()
    heights: tuple[int, ...] = ()
    depths: tuple[int, ...] = ()


@dataclass(frozen=True, slots=True)
class RangeRefreshClaim:
    query_id: int
    token: UUID
    query: DoorRangeQuery


class DoorRangeAnalyzer(Protocol):
    """Run admitted arithmetic outside the caller's database transaction."""

    async def analyze(self, sources: Sequence[CandidateBuild], query: DoorRangeQuery) -> DoorLineAnalysis: ...


class RangePublicationRepository(Protocol):
    async def claim_refresh(self) -> RangeRefreshClaim | None: ...

    async def complete_refresh(self, claim: RangeRefreshClaim) -> None: ...

    async def fail_refresh(self, claim: RangeRefreshClaim, error: str) -> None: ...

    async def register(self, query: DoorRangeQuery) -> int: ...

    async def request_refresh(self, query_id: int) -> bool: ...

    async def list_registered(self) -> Sequence[tuple[int, DoorRangeQuery]]: ...

    async def begin(self, query_id: int, rules_revision_id: int) -> RangeAttempt: ...

    async def save_snapshot(self, run_id: int, document: RangeSnapshotDocument) -> None: ...

    async def get_snapshot(self, run_id: int) -> RangeSnapshotDocument | None: ...

    async def failed_inputs(self, attempt: RangeAttempt) -> RangeSnapshotDocument | None:
        """Return the snapshot of the attempt just before this one if it failed under the same rules."""
        ...

    async def discard(self, run_id: int) -> None:
        """Remove an attempt that saved no snapshot, leaving the one before it as the latest."""
        ...

    async def trim_history(self, *, limit: int) -> int:
        """Remove up to `limit` runs beyond the history every query keeps, and return how many went.

        Active runs and runs still in progress always stay.
        """
        ...

    async def finish(self, run_id: int, result: DoorLineAnalysis) -> None:
        """Complete once, activating exact results only for the latest generation."""
        ...

    async def fail(self, run_id: int, error: str) -> None: ...

    async def get(self, query_id: int) -> RangePublication | None: ...

    async def list_registrations(
        self, filters: RangeListFilters, *, selector: PageSelector, page_size: int
    ) -> Page[RangeRegistration]:
        """List registrations newest first."""
        ...

    async def labels(self, queries: Sequence[tuple[DoorRecordCategory, int | None]]) -> tuple[RangeLabels, ...]:
        """Name each category's tags and version, in the order given."""
        ...


class RangePublicationUnitOfWork(UnitOfWork, Protocol):
    @property
    def record_settings(self) -> RecordSettingsRepository: ...

    @property
    def record_candidates(self) -> DoorCandidateReader: ...

    @property
    def door_ranges(self) -> RangePublicationRepository: ...
