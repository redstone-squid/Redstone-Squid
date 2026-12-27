"""Publish and read door records that cover many openings."""

from collections.abc import Callable, Iterable, Mapping, Sequence

from sqlalchemy import Select, delete, insert, select
from sqlalchemy.ext.asyncio import AsyncSession
from whenever import Instant

from squid.core.catalogue.domain.titles import FormattedTitle
from squid.core.records.application.doors.live import DoorRecordQuery
from squid.core.records.application.doors.span_records import StoredSpanRecord
from squid.core.records.application.doors.spans import ComputedDoorSpan, SpanFormula
from squid.core.records.domain.models import RecordRelease
from squid.core.records.domain.regions.openings import DoorRegionResult
from squid.core.records.domain.regions.spans import OpeningSpan, SpanShape
from squid.core.records.domain.regions.widths import RegionAnalysisStatus
from squid.core.records.models import DoorRegionQuery, DoorSpanHolder, DoorSpanRecord
from squid.core.versions.models import Version

_DISPLAY_ORDER = (SpanShape.HEIGHT, SpanShape.WIDTH, SpanShape.SQUARE, SpanShape.ANY)


class PostgresSpanRecords:
    def __init__(self, active_session: Callable[[], AsyncSession]) -> None:
        self._active_session = active_session

    async def get(self, record_id: int) -> StoredSpanRecord | None:
        row = (await self._active_session().execute(self._rows().where(DoorSpanRecord.id == record_id))).one_or_none()
        return None if row is None else _stored(*row)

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
                key=lambda record: (_DISPLAY_ORDER.index(record.span.shape), record.span.size or 0, record.span.depth),
            )
        )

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
                row.title_parts = parts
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
