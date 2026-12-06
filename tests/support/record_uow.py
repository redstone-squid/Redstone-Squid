"""Committed record state shared by application test scopes."""

from collections.abc import Sequence
from typing import Protocol

from squid.core.records.application.doors.live import DoorRecordQuery
from squid.core.records.application.doors.range_analysis import DoorRangeQuery
from squid.core.records.application.doors.region_publications import (
    DoorRegionPublication,
    DoorRegionReader,
    PointPublication,
)
from squid.core.records.application.ports import (
    DoorRangeRegistry,
    RecordDiagnosticsRepository,
    RecordPublicationRepository,
    RecordQueryRepository,
    RecordQueueRepository,
    RecordSettingsRepository,
)
from tests.support.unit_of_work import PublishingFakeUnitOfWork


class FakeDoorRangeRegistry(DoorRangeRegistry):
    def __init__(self, queries: Sequence[tuple[int, DoorRangeQuery]] = ()) -> None:
        self.queries = tuple(queries)

    async def list_registered(self) -> Sequence[tuple[int, DoorRangeQuery]]:
        return self.queries


class FakeDoorRegionReader(DoorRegionReader):
    def __init__(self, publications: Sequence[DoorRegionPublication] = ()) -> None:
        self.publications = {publication.query.key: publication for publication in publications}

    async def registered(self) -> tuple[DoorRecordQuery, ...]:
        return tuple(publication.query for publication in self.publications.values())

    async def current(self, query: DoorRecordQuery) -> DoorRegionPublication | None:
        return self.publications.get(query.key)

    async def history(self, query: DoorRecordQuery, opening: tuple[int, int, int]) -> tuple[PointPublication, ...]:
        return ()


class RecordStore(
    RecordSettingsRepository,
    RecordQueueRepository,
    RecordPublicationRepository,
    RecordQueryRepository,
    RecordDiagnosticsRepository,
    Protocol,
):
    """One in-memory store that stands in for every record repository."""


class RecordQueryScope(PublishingFakeUnitOfWork[RecordStore]):
    def __init__(
        self,
        state: RecordStore,
        ranges: Sequence[tuple[int, DoorRangeQuery]] = (),
        regions: Sequence[DoorRegionPublication] = (),
    ) -> None:
        super().__init__(state)
        self.record_ranges: DoorRangeRegistry = FakeDoorRangeRegistry(ranges)
        self.record_regions: DoorRegionReader = FakeDoorRegionReader(regions)

    @property
    def record_settings(self) -> RecordStore:
        return self.state

    @property
    def record_queue(self) -> RecordStore:
        return self.state

    @property
    def record_publication(self) -> RecordStore:
        return self.state

    @property
    def record_queries(self) -> RecordStore:
        return self.state

    @property
    def record_diagnostics(self) -> RecordStore:
        return self.state


class RecordScope[CandidatesT](RecordQueryScope):
    def __init__(self, candidates: CandidatesT, runs: RecordStore) -> None:
        super().__init__(runs)
        self.record_candidates = candidates
