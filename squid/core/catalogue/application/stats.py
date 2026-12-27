"""Headline counts for the public catalogue and for one creator."""

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Protocol

from squid.core.builds.application.queries import (
    CreatorBuilds,
    CreatorCollaborator,
    CreatorYear,
    PublicBuildSummary,
)
from squid.core.builds.domain import BuildListFilters, BuildStatus
from squid.core.catalogue.application.portfolio import Portfolio
from squid.core.records.application.doors.span_records import SpanRecordReader, WonSpans
from squid.core.records.application.metrics import RecordHolderSummary
from squid.core.records.domain.build_records import BuildRecords, BuildSpan, RecordFamily
from squid.core.unit_of_work import ReadUnitOfWork, UnitOfWorkFactory


@dataclass(frozen=True, slots=True)
class CatalogueStats:
    """Counts of approved builds, those holding a record, and the people credited on them."""

    builds: int
    record_builds: int
    creators: int


@dataclass(frozen=True, slots=True)
class CreatorStats:
    build_count: int
    builds_by_year: tuple[CreatorYear, ...]
    record_builds: int
    """Builds that hold a record now."""
    records: tuple[RecordFamily, ...]
    """The headline records the builds hold, each once, by family; each title names its build."""
    span_records: tuple[BuildSpan, ...]
    """The sizes each build wins in records that cover many. `records` leaves out single sizes these include."""
    record_holders: tuple[RecordHolderSummary, ...]
    """The builds holding `records` and `span_records`."""
    collaborators: tuple[CreatorCollaborator, ...]
    """The people sharing the most builds, most first, then by name."""

    @classmethod
    def of(
        cls, builds: CreatorBuilds, titles: Collection[BuildRecords], holders: Sequence[PublicBuildSummary]
    ) -> CreatorStats:
        """Summarize a creator's builds and the headline records they hold.

        `holders` are the summaries of the builds holding a headline title or range.
        """
        # A record several of the builds share is listed once, under one of them.
        held = {title.record_id: title for records in titles for title in records.held if title.headline}
        return cls(
            len(builds.build_ids),
            builds.builds_by_year,
            sum(bool(records.held or records.spans) for records in titles),
            RecordFamily.group(held.values()),
            tuple(
                sorted((span for records in titles for span in records.spans), key=lambda s: s.catalogue_name.inline)
            ),
            tuple(RecordHolderSummary.from_build(build) for build in holders),
            builds.collaborators,
        )


class _BuildReads(Protocol):
    async def get_public_summaries(self, build_ids: Sequence[int]) -> Sequence[PublicBuildSummary]: ...

    async def count(self, *, statuses: frozenset[BuildStatus]) -> int: ...

    async def count_creators(self) -> int: ...

    async def creator_builds(self, filters: BuildListFilters) -> CreatorBuilds: ...


class _RecordReads(Protocol):
    async def count_record_holders(self) -> int: ...

    async def build_titles(
        self, build_ids: Collection[int], *, headlines_only: bool = False, won: Mapping[int, WonSpans] | None = None
    ) -> Mapping[int, BuildRecords]: ...


class CatalogueStatsUnitOfWork(ReadUnitOfWork, Protocol):
    @property
    def build_queries(self) -> _BuildReads: ...

    @property
    def record_queries(self) -> _RecordReads: ...

    @property
    def record_spans(self) -> SpanRecordReader: ...


class CatalogueStatsService:
    """Count what the public catalogue shows, matching the totals of the build and record lists."""

    def __init__(self, *, uow_factory: UnitOfWorkFactory[CatalogueStatsUnitOfWork]) -> None:
        self._uow_factory = uow_factory

    async def stats(self) -> CatalogueStats:
        async with self._uow_factory() as uow:
            return CatalogueStats(
                builds=await uow.build_queries.count(statuses=frozenset({BuildStatus.APPROVED})),
                record_builds=await uow.record_queries.count_record_holders(),
                creators=await uow.build_queries.count_creators(),
            )

    async def creator_stats(self, filters: BuildListFilters) -> CreatorStats:
        """Summarize the approved builds in a creator's catalogue listing and the records they hold."""
        async with self._uow_factory() as uow:
            builds = await uow.build_queries.creator_builds(filters)
            won = await uow.record_spans.headlines(builds.build_ids)
            titles = dict(await uow.record_queries.build_titles(builds.build_ids, headlines_only=True, won=won))
            for build_id, ranges in won.items():
                titles[build_id] = replace(titles.get(build_id, BuildRecords()), spans=ranges.for_display())
            holding = {t.build_id for r in titles.values() for t in r.held if t.headline and t.build_id is not None}
            holders = await uow.build_queries.get_public_summaries(sorted(holding | won.keys()))
        return CreatorStats.of(builds, titles.values(), holders)

    async def portfolio(self, filters: BuildListFilters) -> Portfolio:
        async with self._uow_factory() as uow:
            builds = await uow.build_queries.creator_builds(filters)
            summaries = await uow.build_queries.get_public_summaries(builds.build_ids)
            titles = await uow.record_queries.build_titles(builds.build_ids)
        return Portfolio.of(builds, summaries, titles)
