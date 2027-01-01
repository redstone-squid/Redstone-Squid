"""Publish and read door records that cover many openings."""

from collections import defaultdict
from collections.abc import Callable, Collection, Iterable, Sequence
from typing import Any

from sqlalchemy import Select, Text, cast, delete, func, insert, select
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.ext.asyncio import AsyncSession
from whenever import Instant

from squid.core.builds.domain import BuildStatus
from squid.core.builds.domain.openings import Opening
from squid.core.builds.models import Build
from squid.core.catalogue.domain.titles import FormattedTitle
from squid.core.records.application.computation.progress import record_rebuild_checkpoint
from squid.core.records.application.doors.live import DoorRecordQuery
from squid.core.records.application.doors.multi_size_records import (
    MultiSizeWinner,
    MultiSizeWins,
    StoredMultiSizeRecord,
)
from squid.core.records.application.doors.spans import ComputedMultiSizeRecord, SpanFormula
from squid.core.records.domain.models import RecordRelease
from squid.core.records.domain.regions.openings import DoorRegionResult
from squid.core.records.domain.regions.spans import OpeningSpan
from squid.core.records.domain.regions.widths import RegionAnalysisStatus
from squid.core.records.infrastructure.candidates import PostgresRecordCandidateRepository
from squid.core.records.models import ComputationRun, DoorRegionQuery, MultiSizeRecord, MultiSizeRecordHolder
from squid.core.versions.models import Version


class PostgresMultiSizeRecords:
    def __init__(self, active_session: Callable[[], AsyncSession]) -> None:
        self._active_session = active_session

    async def get(self, record_id: int) -> StoredMultiSizeRecord | None:
        row = (await self._active_session().execute(self._rows().where(MultiSizeRecord.id == record_id))).one_or_none()
        return None if row is None else _stored(*row)

    async def get_many(self, record_ids: Iterable[int]) -> dict[int, StoredMultiSizeRecord]:
        rows = await self._active_session().execute(self._rows().where(MultiSizeRecord.id.in_(set(record_ids))))
        return {record.id: record for record in (_stored(*row) for row in rows)}

    async def winners_at(
        self, records: Iterable[StoredMultiSizeRecord], opening: Opening
    ) -> dict[int, MultiSizeWinner]:
        """Find each record's winners at one opening, leaving out records that nobody wins there."""
        candidates = PostgresRecordCandidateRepository(self._active_session)
        volumes: dict[int, dict[int | None, int | None]] = {}
        winners: dict[int, MultiSizeWinner] = {}
        for record in records:
            region = record.result.at(opening)
            if region is None or not region.holder_ids:
                continue
            for build_id in region.holder_ids:
                if build_id not in volumes:
                    build = await candidates.get(build_id)
                    volumes[build_id] = (
                        {found.variant_index: found.volume for found in build.configurations_at(opening)}
                        if build
                        else {}
                    )
            known = [
                volume
                for build_id, variant in region.configurations
                if (volume := volumes.get(build_id, {}).get(variant)) is not None
            ]
            winners[record.id] = MultiSizeWinner(region.holder_ids, min(known, default=None))
        return winners

    async def current(self, queries: Iterable[DoorRecordQuery]) -> tuple[StoredMultiSizeRecord, ...]:
        keys = {query.key for query in queries}
        if not keys:
            return ()
        rows = await self._active_session().execute(
            self._rows().where(DoorRegionQuery.identity_key.in_(keys), ~MultiSizeRecord.retired)
        )
        return tuple(
            sorted(
                (_stored(*row) for row in rows),
                key=lambda record: record.span.sort_key,
            )
        )

    async def headlines(self, build_ids: Collection[int]) -> dict[int, MultiSizeWins]:
        rows = await self._active_session().execute(
            select(MultiSizeRecordHolder.build_id, MultiSizeRecordHolder.record_id)
            .join(Build, Build.id == MultiSizeRecordHolder.build_id)
            .where(
                MultiSizeRecordHolder.build_id.in_(build_ids),
                MultiSizeRecordHolder.headline,
                Build.submission_status == BuildStatus.APPROVED,
            )
        )
        won: dict[int, list[int]] = defaultdict(list)
        for build_id, record_id in rows:
            won[build_id].append(record_id)
        records = await self.get_many({record_id for ids in won.values() for record_id in ids}) if won else {}
        return {
            build_id: MultiSizeWins.from_records(build_id, (records[id_] for id_ in ids))
            for build_id, ids in won.items()
        }

    async def publish(self, run: ComputationRun, computed: Sequence[ComputedMultiSizeRecord]) -> None:
        """Replace every multi-size record.

        A record retires when no door starts its span or no door wins in it. One that can't be
        compared exactly keeps its last result. The caller holds the door publication lock.
        """
        session = self._active_session()
        now = Instant.now()
        query_ids = await self._register_queries(run, computed, now)
        existing = {(row.query_id, _span(row)): row for row in await session.scalars(select(MultiSizeRecord))}
        changed: list[MultiSizeRecord] = []
        renamed: list[MultiSizeRecord] = []
        found: set[tuple[int, OpeningSpan]] = set()
        for item in computed:
            span, result = item.analysis.span, item.analysis.result
            exact = result.status is RegionAnalysisStatus.EXACT
            if exact and not result.regions:
                continue
            if (query_id := query_ids.get(item.query.key)) is None:
                continue
            key = query_id, span
            row = existing.get(key)
            found.add(key)
            parts = item.title.parts()
            if not exact:
                if row is not None and not row.retired:
                    row.title_parts = parts
                continue
            values: dict[str, Any] = {
                "result": result.model_dump(mode="json"),
                "formulas": [formula.model_dump() for formula in item.analysis.formulas],
                "version_id": item.version_id,
                "retired": False,
            }
            if row is None:
                row = MultiSizeRecord(
                    query_id=query_id,
                    shape=span.shape,
                    size=span.size,
                    depth=span.depth,
                    title_parts=parts,
                    changed_at=now,
                    **values,
                )
                session.add(row)
                changed.append(row)
                continue
            if row.title_parts != parts:
                row.title_parts = parts
                renamed.append(row)
            if any(getattr(row, name) != value for name, value in values.items()):
                for name, value in values.items():
                    setattr(row, name, value)
                row.changed_at = now
                changed.append(row)
        for key, row in existing.items():
            if key not in found and not row.retired:
                row.retired = True
                row.changed_at = now
                changed.append(row)
        await session.flush()
        # Every winner has a headline, so a build without one was stored before they were marked
        # and its records before they could be searched.
        holders = MultiSizeRecordHolder
        unmarked = select(holders.build_id).group_by(holders.build_id).having(~func.bool_or(holders.headline))
        old_builds = set(await session.scalars(unmarked))
        unindexed = await session.scalars(select(holders.record_id).where(holders.build_id.in_(old_builds)))
        if keys := sorted({str(id_) for id_ in (*(row.id for row in (*changed, *renamed)), *unindexed)}):
            await session.execute(
                select(func.upsert_search_projection_requests("span", cast(keys, ARRAY(Text)), "upsert"))
            )
        await self._replace_holders(changed, old_builds)

    async def _register_queries(
        self, run: ComputationRun, computed: Sequence[ComputedMultiSizeRecord], now: Instant
    ) -> dict[str, int]:
        """Return the IDs of stored queries by key, first storing those that have a record to publish."""
        session = self._active_session()
        ids = {key: id_ for key, id_ in await session.execute(select(DoorRegionQuery.identity_key, DoorRegionQuery.id))}
        won = {
            item.query.key: item.query
            for item in computed
            if item.analysis.result.status is RegionAnalysisStatus.EXACT and item.analysis.result.regions
        }
        if added := sorted(won.keys() - ids.keys()):
            rows = await session.execute(
                insert(DoorRegionQuery).returning(DoorRegionQuery.identity_key, DoorRegionQuery.id),
                [
                    {
                        "identity_key": key,
                        "identity_document": won[key].model_dump(mode="json"),
                        "latest_run_id": run.id,
                        "checked_at": now,
                    }
                    for key in added
                ],
            )
            ids.update((key, id_) for key, id_ in rows)
        return ids

    async def _replace_holders(self, changed: Sequence[MultiSizeRecord], build_ids: Collection[int]) -> None:
        """Store who wins the changed records, and which records the pages of those builds and `build_ids` show."""
        session = self._active_session()
        changed_ids = {row.id for row in changed}
        holders = MultiSizeRecordHolder
        affected = set(build_ids)
        won: dict[int, set[int]] = defaultdict(set)
        for row in changed:
            if not row.retired:
                for region in DoorRegionResult.model_validate(row.result).regions:
                    for build_id in region.holder_ids:
                        won[build_id].add(row.id)
        affected.update(won, await session.scalars(select(holders.build_id).where(holders.record_id.in_(changed_ids))))
        if not affected:
            return
        # Which records a build's page shows depends on all it wins, so keep its unchanged ones too.
        previous = delete(holders).where(holders.build_id.in_(affected)).returning(holders.build_id, holders.record_id)
        for build_id, record_id in await session.execute(previous):
            if record_id not in changed_ids:
                won[build_id].add(record_id)
        records = await self.get_many({record_id for ids in won.values() for record_id in ids})
        rows: list[dict[str, object]] = []
        for build_id, ids in sorted(won.items()):
            record_rebuild_checkpoint("choosing the ranges on door pages")
            headlines = MultiSizeWins.from_records(build_id, (records[id_] for id_ in ids)).headlines()
            shown = {win.record.id for win in headlines.wins}
            rows.extend({"record_id": id_, "build_id": build_id, "headline": id_ in shown} for id_ in sorted(ids))
        if rows:
            await session.execute(insert(holders), rows)

    @staticmethod
    def _rows() -> Select[MultiSizeRecord, DoorRegionQuery, Version]:
        return (
            select(MultiSizeRecord, DoorRegionQuery, Version)
            .join(DoorRegionQuery, DoorRegionQuery.id == MultiSizeRecord.query_id)
            .outerjoin(Version, Version.id == MultiSizeRecord.version_id)
        )


def _span(row: MultiSizeRecord) -> OpeningSpan:
    return OpeningSpan(shape=row.shape, size=row.size, depth=row.depth)


def _stored(row: MultiSizeRecord, query: DoorRegionQuery, version: Version | None) -> StoredMultiSizeRecord:
    return StoredMultiSizeRecord(
        id=row.id,
        query=DoorRecordQuery.model_validate(query.identity_document),
        span=_span(row),
        title=FormattedTitle.from_parts(row.title_parts),
        result=DoorRegionResult.model_validate(row.result),
        formulas=tuple(SpanFormula.model_validate(formula) for formula in row.formulas),
        release=None if version is None else RecordRelease.from_version(version.id, version.release),
        changed_at=row.changed_at.to_stdlib(),
        retired=row.retired,
    )
