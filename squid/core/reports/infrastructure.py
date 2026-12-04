"""Report queries bound to the current transaction."""

from collections.abc import Callable, Sequence

from sqlalchemy import ColumnElement, func, select, text, true, tuple_, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from squid.core.reports.domain import ReportKind, ReportStatus
from squid.core.reports.models import CatalogueReport, ReportGroup


class CatalogueReportRepository:
    def __init__(self, session: Callable[[], AsyncSession]) -> None:
        self._session = session

    async def file(self, report: CatalogueReport) -> int:
        """Store an open report, or replace the note and category of the reporter's open one."""
        values = {
            "build_id": report.build_id,
            "kind": report.kind,
            "category": report.category,
            "note": report.note,
            "reporter_id": report.reporter_id,
        }
        query = insert(CatalogueReport).values(values)
        query = query.on_conflict_do_update(
            index_elements=["build_id", "kind", "reporter_id"],
            index_where=text("status = 'open'"),
            set_={"note": query.excluded.note, "category": query.excluded.category},
        )
        report_id = await self._session().scalar(query.returning(CatalogueReport.id))
        assert report_id is not None
        return report_id

    async def open_groups(self, offset: int, limit: int) -> list[ReportGroup]:
        """Page open groups by their oldest report."""
        keys = (
            select(CatalogueReport.build_id, CatalogueReport.kind)
            .where(CatalogueReport.status == ReportStatus.OPEN)
            .group_by(CatalogueReport.build_id, CatalogueReport.kind)
            .order_by(func.min(CatalogueReport.id))
            .offset(offset)
            .limit(limit)
        )
        order = [(row.build_id, row.kind) for row in await self._session().execute(keys)]
        if not order:
            return []
        reports = await self._open(tuple_(CatalogueReport.build_id, CatalogueReport.kind).in_(order))
        return [
            ReportGroup(build_id, kind, tuple(r for r in reports if (r.build_id, r.kind) == (build_id, kind)))
            for build_id, kind in order
        ]

    async def open_for_build(self, build_id: int) -> list[CatalogueReport]:
        return await self._open(CatalogueReport.build_id == build_id)

    async def resolve(
        self, build_id: int, kind: ReportKind | None, status: ReportStatus, reviewer_id: int
    ) -> Sequence[CatalogueReport]:
        """Close every open report of the kind on the build, or of every kind for None, and return them."""
        query = (
            update(CatalogueReport)
            .where(
                CatalogueReport.build_id == build_id,
                true() if kind is None else CatalogueReport.kind == kind,
                CatalogueReport.status == ReportStatus.OPEN,
            )
            .values(status=status, reviewer_id=reviewer_id, resolved_at=func.now())
            .returning(CatalogueReport)
            .execution_options(synchronize_session=False)
        )
        return (await self._session().scalars(query)).all()

    async def _open(self, condition: ColumnElement[bool]) -> list[CatalogueReport]:
        query = select(CatalogueReport).where(CatalogueReport.status == ReportStatus.OPEN, condition)
        return list(await self._session().scalars(query.order_by(CatalogueReport.id)))
