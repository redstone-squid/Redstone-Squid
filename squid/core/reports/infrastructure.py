"""Report queries bound to the current transaction."""

from collections.abc import Callable, Sequence
from uuid import uuid4

from sqlalchemy import ColumnElement, func, select, text, true, tuple_, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from squid.core.builds.domain import BuildStatus
from squid.core.builds.models import Build
from squid.core.pagination import Page, PageSelector
from squid.core.persistence.paging import KeysetOrder
from squid.core.reports.domain import ReportKind, ReportStatus
from squid.core.reports.models import CatalogueReport, ReportGroup

# The kind says whether a report names a build or a record, so the kind and whichever ID is set
# identify its group.
_GROUP = (CatalogueReport.kind, func.coalesce(CatalogueReport.build_id, CatalogueReport.record_id))


def visible_report(submitter_id: int | None) -> ColumnElement[bool]:
    visible = Build.submission_status == BuildStatus.APPROVED
    if submitter_id is not None:
        visible = visible | (Build.submitter_account_id == submitter_id)
    return (
        CatalogueReport.record_id.is_not(None)
        | select(Build.id).where(Build.id == CatalogueReport.build_id, visible).exists()
    )


class PostgresCatalogueReportRepository:
    def __init__(self, active_session: Callable[[], AsyncSession]) -> None:
        self._active_session = active_session

    async def file(self, report: CatalogueReport) -> int:
        """Store an open report, or replace the note and category of the reporter's open one."""
        values = {
            "build_id": report.build_id,
            "record_id": report.record_id,
            "kind": report.kind,
            "category": report.category,
            "note": report.note,
            "reporter_id": report.reporter_id,
        }
        query = insert(CatalogueReport).values(values)
        if report.record_id is None:
            query = query.on_conflict_do_update(
                index_elements=["build_id", "kind", "reporter_id"],
                index_where=text("status = 'open'"),
                set_={"note": query.excluded.note, "category": query.excluded.category},
            )
        else:
            query = query.on_conflict_do_update(
                index_elements=["record_id", "reporter_id"],
                index_where=text("status = 'open' AND record_id IS NOT NULL"),
                set_={"note": query.excluded.note},
            )
        report_id = await self._active_session().scalar(query.returning(CatalogueReport.id))
        assert report_id is not None
        return report_id

    def _group_keys(self):
        # Staff answer the description cleanup's own questions elsewhere, unless a member reported the same.
        return (
            select(_GROUP[0], _GROUP[1].label("subject_id"))
            .where(CatalogueReport.status == ReportStatus.OPEN)
            .group_by(*_GROUP)
            .having(func.bool_or(CatalogueReport.cleanup_revision.is_(None)))
            .order_by(func.min(CatalogueReport.id))
        )

    def _visible_groups(self, all_builds: bool, submitter_id: int | None):
        keys = self._group_keys()
        if not all_builds:
            keys = keys.where(visible_report(submitter_id))
        return keys

    async def inbox_group(
        self, offset: int, *, all_builds: bool, submitter_id: int | None
    ) -> tuple[ReportGroup | None, bool]:
        keys = self._visible_groups(all_builds, submitter_id)
        window = keys.offset(offset).limit(2).add_columns(func.min(CatalogueReport.id).label("oldest")).cte()
        # Select members and lookahead in the same snapshot as the two visible keys.
        key = select(window.c.kind, window.c.subject_id).order_by(window.c.oldest).limit(1)
        more = select(window.c.oldest).offset(1).exists()
        statement = (
            select(CatalogueReport, more)
            .where(CatalogueReport.status == ReportStatus.OPEN, tuple_(*_GROUP).in_(key))
            .order_by(CatalogueReport.id)
        )
        rows = (await self._active_session().execute(statement)).all()
        if not rows:
            return None, False
        report, has_next = rows[0]
        return ReportGroup(report.build_id, report.record_id, report.kind, tuple(row[0] for row in rows)), has_next

    async def open_groups(
        self, selector: PageSelector, page_size: int, *, all_builds: bool, submitter_id: int | None
    ) -> Page[ReportGroup]:
        """Page open groups by their oldest report."""
        keys = (
            self._visible_groups(all_builds, submitter_id)
            .order_by(None)
            .add_columns(func.min(CatalogueReport.id).label("oldest"))
            .subquery()
        )
        session = self._active_session()
        key = keys.c.oldest
        page = await KeysetOrder("reports_oldest", key, key, descending=False).page(
            session, select(keys.c.kind, keys.c.subject_id), selector, page_size=page_size
        )
        grouped: dict[tuple[ReportKind, int], list[CatalogueReport]] = {key: [] for key in page.items}
        if grouped:
            for report in await self._open(tuple_(*_GROUP).in_(page.items)):
                subject_id = report.build_id if report.build_id is not None else report.record_id
                assert subject_id is not None
                grouped[report.kind, subject_id].append(report)
        groups = tuple(
            ReportGroup(members[0].build_id, members[0].record_id, kind, tuple(members))
            for (kind, _), members in grouped.items()
            if members
        )
        return page.with_items(groups)

    async def open_for_build(self, build_id: int) -> list[CatalogueReport]:
        return await self._open(CatalogueReport.build_id == build_id)

    async def resolve_build(
        self, build_id: int, kind: ReportKind | None, status: ReportStatus, reviewer_id: int
    ) -> Sequence[CatalogueReport]:
        """Close every open report of the kind on the build, or of every kind for None, and return them."""
        kinds = true() if kind is None else CatalogueReport.kind == kind
        return await self._resolve(CatalogueReport.build_id == build_id, kinds, status=status, reviewer_id=reviewer_id)

    async def resolve_record(self, record_id: int, status: ReportStatus, reviewer_id: int) -> Sequence[CatalogueReport]:
        """Close every open report on the record and return them."""
        return await self._resolve(CatalogueReport.record_id == record_id, status=status, reviewer_id=reviewer_id)

    async def _resolve(
        self, *conditions: ColumnElement[bool], status: ReportStatus, reviewer_id: int
    ) -> Sequence[CatalogueReport]:
        query = (
            update(CatalogueReport)
            .where(*conditions, CatalogueReport.status == ReportStatus.OPEN)
            .values(status=status, reviewer_id=reviewer_id, resolved_at=func.now(), resolution_id=uuid4())
            .returning(CatalogueReport)
            .execution_options(synchronize_session=False)
        )
        return (await self._active_session().scalars(query)).all()

    async def _open(self, condition: ColumnElement[bool]) -> list[CatalogueReport]:
        query = select(CatalogueReport).where(CatalogueReport.status == ReportStatus.OPEN, condition)
        return list(await self._active_session().scalars(query.order_by(CatalogueReport.id)))
