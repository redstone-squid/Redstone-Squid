"""Headline counts for the public catalogue and for one creator."""

from collections.abc import Collection, Mapping
from dataclasses import dataclass
from typing import Protocol

from squid.core.actors import ActingContext, application_operation
from squid.core.builds.application.queries import CreatorBuilds, CreatorCollaborator, CreatorYear
from squid.core.builds.domain import BuildListFilters, BuildStatus
from squid.core.catalogue.domain.titles import CatalogueName
from squid.core.records.application.read_models import ALL_RECORDS, RecordListFilters
from squid.core.records.domain.build_records import BuildRecords
from squid.core.unit_of_work import UnitOfWork, UnitOfWorkFactory
from squid.core.versions.domain import Edition


@dataclass(frozen=True, slots=True)
class CatalogueStats:
    """Counts of approved builds, current records, and the people credited on them."""

    builds: int
    records: int
    creators: int


@dataclass(frozen=True, slots=True)
class CreatorRecord:
    id: int
    catalogue_name: CatalogueName
    edition: Edition


@dataclass(frozen=True, slots=True)
class CreatorStats:
    build_count: int
    builds_by_year: tuple[CreatorYear, ...]
    records_held: tuple[CreatorRecord, ...]
    records_ever: int
    collaborators: tuple[CreatorCollaborator, ...]
    """The people sharing the most builds, most first, then by name."""

    @classmethod
    def of(cls, builds: CreatorBuilds, titles: Collection[BuildRecords]) -> CreatorStats:
        """Summarize a creator's builds and the titles those builds hold or held, each title once."""
        held = {
            title.record_id: CreatorRecord(title.record_id, title.catalogue_name, title.edition)
            for records in titles
            for title in records.held
        }
        former = {title.record_id for records in titles for title in records.former}
        return cls(
            len(builds.build_ids),
            builds.builds_by_year,
            tuple(sorted(held.values(), key=lambda record: (record.catalogue_name.inline, record.id))),
            len(former | held.keys()),
            builds.collaborators,
        )


class _BuildReads(Protocol):
    async def count(self, *, statuses: frozenset[BuildStatus]) -> int: ...

    async def count_creators(self) -> int: ...

    async def creator_builds(self, filters: BuildListFilters) -> CreatorBuilds: ...


class _RecordReads(Protocol):
    async def count_published_records(self, *, filters: RecordListFilters) -> int: ...

    async def build_titles(self, build_ids: Collection[int]) -> Mapping[int, BuildRecords]: ...


class CatalogueStatsUnitOfWork(UnitOfWork, Protocol):
    @property
    def builds(self) -> _BuildReads: ...

    @property
    def record_queries(self) -> _RecordReads: ...


class CatalogueStatsService:
    """Count what the public catalogue shows, matching the totals of the build and record lists."""

    def __init__(self, *, uow_factory: UnitOfWorkFactory[CatalogueStatsUnitOfWork]) -> None:
        self._uow_factory = uow_factory

    @application_operation
    async def stats(self, *, context: ActingContext) -> CatalogueStats:
        async with self._uow_factory() as uow:
            return CatalogueStats(
                builds=await uow.builds.count(statuses=frozenset({BuildStatus.APPROVED})),
                records=await uow.record_queries.count_published_records(filters=ALL_RECORDS),
                creators=await uow.builds.count_creators(),
            )

    @application_operation
    async def creator_stats(self, filters: BuildListFilters, *, context: ActingContext) -> CreatorStats:
        """Summarize the approved builds in a creator's catalogue listing and the records they hold."""
        async with self._uow_factory() as uow:
            builds = await uow.builds.creator_builds(filters)
            titles = await uow.record_queries.build_titles(builds.build_ids)
        return CreatorStats.of(builds, titles.values())
