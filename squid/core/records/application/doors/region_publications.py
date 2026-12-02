"""Published door record regions and the awards they establish at each opening."""

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from squid.core.catalogue.domain.titles import CatalogueName
from squid.core.pagination import Page, PageSelector
from squid.core.records.application.doors.live import DoorRecordQuery
from squid.core.records.domain import CandidateGap
from squid.core.records.domain.regions.openings import DoorRegionResult
from squid.core.versions.domain import Edition


@dataclass(frozen=True, slots=True)
class DoorRegionAttempt:
    run_id: int
    rules_revision_id: int
    input_generation: int
    version_id: int | None
    captured_at: datetime | None
    checked_at: datetime
    snapshot_digest: str | None
    result: DoorRegionResult | None
    retired: bool


@dataclass(frozen=True, slots=True)
class DoorRegionPublication:
    query: DoorRecordQuery
    latest: DoorRegionAttempt
    published: DoorRegionAttempt | None
    last_checked_at: datetime
    category_name: CatalogueName | None = None
    version_label: str | None = None


@dataclass(frozen=True, slots=True)
class PointPublication:
    """First publication in a contiguous period with this outcome at the opening."""

    published_at: datetime
    run_id: int
    rules_revision_id: int
    version_id: int | None
    holder_ids: tuple[int, ...]
    tied_ids: tuple[int, ...]
    gaps: tuple[CandidateGap, ...]
    configurations: tuple[tuple[int, int | None], ...]
    retired: bool


class DoorRegionReader(Protocol):
    async def registered(self) -> tuple[DoorRecordQuery, ...]: ...

    async def list_current(
        self, *, selector: PageSelector, page_size: int, edition: Edition | None = None
    ) -> Page[DoorRegionPublication]: ...

    async def current(self, query: DoorRecordQuery) -> DoorRegionPublication | None: ...

    async def history(self, query: DoorRecordQuery, opening: tuple[int, int, int]) -> tuple[PointPublication, ...]: ...
