"""Publish and read door records that cover many openings."""

from collections.abc import Callable, Iterable, Mapping, Sequence

from sqlalchemy import Select, Text, cast, delete, func, insert, select
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.ext.asyncio import AsyncSession
from whenever import Instant

from squid.core.builds.domain import BuildStatus
from squid.core.builds.domain.openings import Opening
from squid.core.builds.models import Build
from squid.core.catalogue.domain.titles import FormattedTitle
from squid.core.records.application.doors.live import DoorRecordQuery
from squid.core.records.application.doors.span_records import SpanWinner, StoredSpanRecord, WonSpans
from squid.core.records.application.doors.spans import ComputedDoorSpan, SpanFormula
from squid.core.records.domain.models import RecordRelease
from squid.core.records.domain.regions.openings import DoorRegionResult
from squid.core.records.domain.regions.spans import OpeningSpan
from squid.core.records.domain.regions.widths import RegionAnalysisStatus
from squid.core.records.infrastructure.candidates import PostgresRecordCandidateRepository
from squid.core.records.models import DoorRegionQuery, DoorSpanHolder, DoorSpanRecord
from squid.core.versions.models import Version


class PostgresSpanRecords:
    def __init__(self, active_session: Callable[[], AsyncSession]) -> None:
        self._active_session = active_session

    async def get(self, record_id: int) -> StoredSpanRecord | None:
        row = (await self._active_session().execute(self._rows().where(DoorSpanRecord.id == record_id))).one_or_none()
        return None if row is None else _stored(*row)

    async def get_many(self, record_ids: Iterable[int]) -> dict[int, StoredSpanRecord]:
        rows = await self._active_session().execute(self._rows().where(DoorSpanRecord.id.in_(set(record_ids))))
        return {record.id: record for record in (_stored(*row) for row in rows)}

    async def winners_at(self, records: Iterable[StoredSpanRecord], opening: Opening) -> dict[int, SpanWinner]:
        """Find each record's winners at one opening, leaving out records that nobody wins there."""
        candidates = PostgresRecordCandidateRepository(self._active_session)
        volumes: dict[int, dict[int | None, int | None]] = {}
        winners: dict[int, SpanWinner] = {}
        for record in records:
            region = record.result.at(opening)
            if region is None or not region.holder_ids:
                continue
            for build_id in region.holder_ids:
                if build_id not in volumes:
                    build = await candidates.get(build_id)
                    volumes[build_id] = (
                        {found.branch_index: found.volume for found in build.configurations_at(opening)}
                        if build
                        else {}
                    )
            known = [
                volume
                for build_id, branch in region.configurations
                if (volume := volumes.get(build_id, {}).get(branch)) is not None
            ]
            winners[record.id] = SpanWinner(region.holder_ids, min(known, default=None))
        return winners

    async def current(self, queries: Iterable[DoorRecordQuery]) -> tuple[StoredSpanRecord, ...]:
        keys = {query.key for query in queries}
        if not keys:
            return ()
        rows = await self._active_session().execute(
            self._rows().where(DoorRegionQuery.identity_key.in_(keys), ~DoorSpanRecord.retired)
        )
        return tuple(
            sorted(
                (_stored(*row) for row in rows),
                key=lambda record: record.span.sort_key,
            )
        )

    async def won_by(self, build_id: int) -> WonSpans:
        rows = await self._active_session().execute(
            self._rows()
            .join(DoorSpanHolder, DoorSpanHolder.record_id == DoorSpanRecord.id)
            .join(Build, Build.id == DoorSpanHolder.build_id)
            .where(Build.id == build_id, Build.submission_status == BuildStatus.APPROVED)
        )
        return WonSpans.from_records(build_id, (_stored(*row) for row in rows))

    async def publish(
        self, computed: Mapping[int, Sequence[ComputedDoorSpan]], versions: Mapping[int, int | None]
    ) -> None:
        """Replace the span records of every region query, given by query ID with the release each compared.

        A record retires when no door starts its span or no door wins in it. One that can't be
        compared exactly keeps its last result. The caller holds the door publication lock.
        """
        session = self._active_session()
        now = Instant.now()
        existing = {(row.query_id, _span(row)): row for row in await session.scalars(select(DoorSpanRecord))}
        changed: list[DoorSpanRecord] = []
        renamed: list[DoorSpanRecord] = []
        found: set[tuple[int, OpeningSpan]] = set()
        for query_id, spans in computed.items():
            for item in spans:
                span, result = item.analysis.span, item.analysis.result
                key = query_id, span
                row = existing.get(key)
                exact = result.status is RegionAnalysisStatus.EXACT
                if exact and not result.regions:
                    continue
                found.add(key)
                parts = item.title.parts()
                if not exact:
                    if row is not None and not row.retired:
                        row.title_parts = parts
                    continue
                values = {
                    "result": result.model_dump(mode="json"),
                    "formulas": [formula.model_dump() for formula in item.analysis.formulas],
                    "version_id": versions[query_id],
                    "retired": False,
                }
                if row is None:
                    row = DoorSpanRecord(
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
        if keys := [str(row.id) for row in (*changed, *renamed)]:
            await session.execute(
                select(func.upsert_search_projection_requests("span", cast(keys, ARRAY(Text)), "upsert"))
            )
        if not changed:
            return
        await session.execute(delete(DoorSpanHolder).where(DoorSpanHolder.record_id.in_([row.id for row in changed])))
        holders = [
            {"record_id": row.id, "build_id": build_id}
            for row in changed
            if not row.retired
            for build_id in sorted(
                {id_ for region in DoorRegionResult.model_validate(row.result).regions for id_ in region.holder_ids}
            )
        ]
        if holders:
            await session.execute(insert(DoorSpanHolder), holders)

    @staticmethod
    def _rows() -> Select[DoorSpanRecord, DoorRegionQuery, Version]:
        return (
            select(DoorSpanRecord, DoorRegionQuery, Version)
            .join(DoorRegionQuery, DoorRegionQuery.id == DoorSpanRecord.query_id)
            .outerjoin(Version, Version.id == DoorSpanRecord.version_id)
        )


def _span(row: DoorSpanRecord) -> OpeningSpan:
    return OpeningSpan(shape=row.shape, size=row.size, depth=row.depth)


def _stored(row: DoorSpanRecord, query: DoorRegionQuery, version: Version | None) -> StoredSpanRecord:
    return StoredSpanRecord(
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
