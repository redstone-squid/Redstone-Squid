"""Committed record state shared by application test scopes."""

from collections.abc import Sequence

from squid.core.records.application.doors.range_analysis import DoorRangeQuery
from squid.core.records.application.ports import DoorRangeRegistry
from tests.support.unit_of_work import PublishingFakeUnitOfWork


class FakeDoorRangeRegistry(DoorRangeRegistry):
    def __init__(self, queries: Sequence[tuple[int, DoorRangeQuery]] = ()) -> None:
        self.queries = tuple(queries)

    async def list_registered(self) -> Sequence[tuple[int, DoorRangeQuery]]:
        return self.queries


class RecordQueryScope[RunsT](PublishingFakeUnitOfWork[RunsT]):
    def __init__(self, state: RunsT, ranges: Sequence[tuple[int, DoorRangeQuery]] = ()) -> None:
        super().__init__(state)
        self.record_ranges: DoorRangeRegistry = FakeDoorRangeRegistry(ranges)

    @property
    def records(self) -> RunsT:
        return self.state


class RecordScope[CandidatesT, RunsT](RecordQueryScope[RunsT]):
    def __init__(self, candidates: CandidatesT, runs: RunsT) -> None:
        super().__init__(runs)
        self.record_candidates = candidates
