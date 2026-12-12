"""Committed record state shared by application test scopes."""

from collections.abc import Sequence
from typing import Protocol, override

from squid.core.door_ranges.application.analysis import DoorRangeQuery
from squid.core.records.application.candidates import CandidateBuild
from squid.core.records.application.doors.live import DoorRecordQuery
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
    RecordQueue,
    RecordSettingsRepository,
)
from squid.core.records.domain import BuildKind
from tests.support.unit_of_work import PublishingFakeUnitOfWork


class FakeCandidates:
    def __init__(self, candidates: Sequence[CandidateBuild]) -> None:
        self.candidates = tuple(candidates)

    async def bedrock_version_ids(self) -> frozenset[int]:
        return frozenset()

    async def begin_computation(self) -> None:
        pass

    async def list_confirmed(self, kind: BuildKind) -> Sequence[CandidateBuild]:
        return tuple(candidate for candidate in self.candidates if candidate.kind is kind)

    async def get(self, build_id: int) -> CandidateBuild | None:
        return next((c for c in self.candidates if c.candidate.build_id == build_id), None)

    async def list_for_door_widths(
        self,
        height: int,
        depth: int,
        orientation: str,
        version_id: int | None,
        *,
        edition: str = "Java",
        minimum: int,
        maximum: int | None,
    ) -> Sequence[CandidateBuild]:
        return tuple(
            candidate
            for candidate in self.candidates
            if candidate.door is not None
            and candidate.door.orientation == orientation
            and (version_id is None or version_id in candidate.version_ids)
            and (
                candidate.parameterization is not None
                or (
                    candidate.door_opening is not None
                    and candidate.door_opening[1:] == (height, depth)
                    and candidate.door_opening[0] >= minimum
                    and (maximum is None or candidate.door_opening[0] <= maximum)
                )
            )
        )


class FakeDoorRangeRegistry(DoorRangeRegistry):
    def __init__(self, queries: Sequence[tuple[int, DoorRangeQuery]] = ()) -> None:
        self.queries = tuple(queries)

    @override
    async def list_registered(self) -> Sequence[tuple[int, DoorRangeQuery]]:
        return self.queries


class FakeDoorRegionReader(DoorRegionReader):
    def __init__(self, publications: Sequence[DoorRegionPublication] = ()) -> None:
        self.publications = {publication.query.key: publication for publication in publications}

    @override
    async def registered(self) -> tuple[DoorRecordQuery, ...]:
        return tuple(publication.query for publication in self.publications.values())

    @override
    async def current(self, query: DoorRecordQuery) -> DoorRegionPublication | None:
        return self.publications.get(query.key)

    @override
    async def history(self, query: DoorRecordQuery, opening: tuple[int, int, int]) -> tuple[PointPublication, ...]:
        return ()


class RecordStore(
    RecordSettingsRepository,
    RecordQueue,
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
        candidates: Sequence[CandidateBuild] = (),
    ) -> None:
        super().__init__(state)
        self.record_candidates = FakeCandidates(candidates)
        self.door_ranges: DoorRangeRegistry = FakeDoorRangeRegistry(ranges)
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


class RecordScope(RecordQueryScope):
    def __init__(self, candidates: FakeCandidates, runs: RecordStore) -> None:
        super().__init__(runs)
        self.record_candidates = candidates
