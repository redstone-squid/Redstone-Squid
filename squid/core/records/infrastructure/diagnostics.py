"""Diagnostics over published records for staff."""

from collections import defaultdict
from collections.abc import Callable, Sequence

from sqlalchemy import exists, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from squid.core.builds.domain.models import BuildKind
from squid.core.pagination import FIRST_PAGE, Page, PageSelector
from squid.core.persistence.paging import KeysetOrder
from squid.core.records.application.inspection import RecordDrift, RecordMissingFacts, RecordNameDiagnostic
from squid.core.records.application.ports import StoredRecord
from squid.core.records.domain import RecordCriterion, RecordFact, RecordVersionShortcut
from squid.core.records.infrastructure.publication import category_memberships
from squid.core.records.infrastructure.reads import record_in_scope, titled_records
from squid.core.records.models import RecordDrift as RecordDriftRow
from squid.core.records.models import RecordTitle
from squid.core.records.timeline_models import Record, TimelineCurrent, TimelineOutcome


class PostgresRecordDiagnostics:
    """Gaps, title diagnostics, stored records and audit drift for staff."""

    def __init__(self, active_session: Callable[[], AsyncSession]) -> None:
        self._active_session = active_session

    async def list_gaps(self, *, kind: BuildKind | None = None) -> Sequence[RecordMissingFacts]:
        """List records whose current results missing facts could change, merging their scopes' gaps."""
        session = self._active_session()
        statement = (
            select(TimelineCurrent.record_id, TimelineOutcome.payload["gaps"])
            .join(TimelineOutcome, TimelineOutcome.id == TimelineCurrent.outcome_id)
            .where(func.jsonb_array_length(TimelineOutcome.payload["gaps"]) > 0)
        )
        if kind is not None:
            statement = statement.join(Record, Record.id == TimelineCurrent.record_id).where(Record.build_kind == kind)
        gaps: dict[int, set[tuple[int, str]]] = defaultdict(set)
        for record_id, entries in await session.execute(statement):
            gaps[record_id].update((build_id, fact) for build_id, fact in entries)
        records = await titled_records(session, gaps)
        return tuple(
            RecordMissingFacts(
                record_id=record_id,
                catalogue_name=title.name_for_category(record.category.identity, record.criterion),
                criterion=RecordCriterion(record.criterion),
                build_ids=tuple(build_id for build_id, _ in sorted(gaps[record_id])),
                fields=tuple(RecordFact(fact) for _, fact in sorted(gaps[record_id])),
                build_kind=BuildKind(record.build_kind),
            )
            for record_id, (record, title) in sorted(records.items())
        )

    async def list_title_gaps(self, *, kind: BuildKind | None = None) -> Sequence[RecordNameDiagnostic]:
        """List the latest names of records with current results that contain formatter diagnostics."""
        session = self._active_session()
        statement = (
            select(Record.id, Record.build_kind, RecordTitle)
            .join(RecordTitle, RecordTitle.id == RecordTitle.latest_id(Record.id))
            .where(
                exists().where(TimelineCurrent.record_id == Record.id),
                RecordTitle.title_diagnostics != [],
            )
            .order_by(Record.id)
        )
        if kind is not None:
            statement = statement.where(Record.build_kind == kind)
        return tuple(
            RecordNameDiagnostic(
                record_id=record_id,
                title=title.catalogue_name.inline,
                diagnostics=tuple(title.title_diagnostics),
                build_kind=BuildKind(build_kind),
            )
            for record_id, build_kind, title in await session.execute(statement)
        )

    async def stored_record(self, record_id: int, version: str = RecordVersionShortcut.ALL_TIME) -> StoredRecord | None:
        session = self._active_session()
        result = await record_in_scope(session, record_id=record_id, version=version)
        if result is None:
            return None
        category = (result.version_id, result.category)
        memberships = await category_memberships(session, frozenset({category}), {result.category: result.category_id})
        membership = memberships.get(category)
        return StoredRecord(
            record_id=record_id,
            catalogue_name=result.catalogue_name,
            kind=result.build_kind,
            criterion=result.criterion,
            version_id=result.version_id,
            category=result.category,
            holder_build_ids=result.holder_build_ids,
            gaps=result.result.ranking.gaps,
            member_build_ids=tuple(membership.build_ids) if membership else (),
            frontier=result.result.frontier,
        )

    async def list_drift(self, *, selector: PageSelector = FIRST_PAGE, page_size: int) -> Page[RecordDrift]:
        order = KeysetOrder("newest", RecordDriftRow.id, RecordDriftRow.id, descending=True)
        page = await order.page(
            self._active_session(),
            select(RecordDriftRow, RecordTitle).outerjoin(
                RecordTitle, RecordTitle.id == RecordTitle.latest_id(RecordDriftRow.record_id)
            ),
            selector,
            page_size=page_size,
            count=select(func.count()).select_from(RecordDriftRow),
        )
        return page.with_items(
            RecordDrift(
                id=row.id,
                record_id=row.record_id,
                version_id=row.version_id,
                catalogue_name=title.catalogue_name if title else None,
                run_id=row.run_id,
                detected_at=row.detected_at.to_stdlib(),
                published=row.published,
                computed=row.computed,
            )
            for row, title in page.items
        )
