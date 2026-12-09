"""Diagnostics over published records for staff."""

from collections import defaultdict
from collections.abc import Callable, Sequence
from dataclasses import replace

from sqlalchemy import exists, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from squid.core.pagination import FIRST_PAGE, Page, PageSelector
from squid.core.persistence.paging import KeysetOrder
from squid.core.records.application.inspection import RecordDrift, RecordGap, RecordNameDiagnostic
from squid.core.records.application.ports import StoredRecord
from squid.core.records.domain import BuildKind, RecordCriterion, RecordFact, RecordVersionShortcut
from squid.core.records.infrastructure.publication import category_memberships
from squid.core.records.infrastructure.reads import title_definitions, title_standing
from squid.core.records.models import RecordDefinition
from squid.core.records.models import RecordDrift as RecordDriftRow
from squid.core.records.timeline_models import TimelineCurrent, TimelineOutcome, TimelineTitle


class PostgresRecordDiagnostics:
    """Gaps, title diagnostics, stored records and backstop drift for staff."""

    def __init__(self, active_session: Callable[[], AsyncSession]) -> None:
        self._active_session = active_session

    async def list_gaps(self, *, kind: BuildKind | None = None) -> Sequence[RecordGap]:
        """List titles whose current standings missing facts could change, merging their scopes' gaps."""
        session = self._active_session()
        statement = (
            select(TimelineCurrent.title_id, TimelineOutcome.payload["gaps"])
            .join(TimelineOutcome, TimelineOutcome.id == TimelineCurrent.outcome_id)
            .where(func.jsonb_array_length(TimelineOutcome.payload["gaps"]) > 0)
        )
        if kind is not None:
            statement = statement.join(TimelineTitle, TimelineTitle.id == TimelineCurrent.title_id).where(
                TimelineTitle.build_kind == kind
            )
        gaps: dict[int, set[tuple[int, str]]] = defaultdict(set)
        for title_id, entries in await session.execute(statement):
            gaps[title_id].update((build_id, fact) for build_id, fact in entries)
        titles = await title_definitions(session, gaps)
        return tuple(
            RecordGap(
                record_id=title_id,
                catalogue_name=definition.name_for_category(title.category.identity, title.base_title),
                criterion=RecordCriterion(title.base_title),
                build_ids=tuple(build_id for build_id, _ in sorted(gaps[title_id])),
                fields=tuple(RecordFact(fact) for _, fact in sorted(gaps[title_id])),
                build_kind=BuildKind(title.build_kind),
            )
            for title_id, (title, definition) in sorted(titles.items())
        )

    async def list_title_gaps(self, *, kind: BuildKind | None = None) -> Sequence[RecordNameDiagnostic]:
        """List the latest names of titles with current standings that contain formatter diagnostics."""
        session = self._active_session()
        statement = (
            select(TimelineTitle.id, TimelineTitle.build_kind, RecordDefinition)
            .join(RecordDefinition, RecordDefinition.id == RecordDefinition.latest_id(TimelineTitle.id))
            .where(
                exists().where(TimelineCurrent.title_id == TimelineTitle.id),
                RecordDefinition.title_diagnostics != [],
            )
            .order_by(TimelineTitle.id)
        )
        if kind is not None:
            statement = statement.where(TimelineTitle.build_kind == kind)
        return tuple(
            RecordNameDiagnostic(
                record_id=title_id,
                title=definition.catalogue_name.inline,
                diagnostics=tuple(definition.title_diagnostics),
                build_kind=BuildKind(build_kind),
            )
            for title_id, build_kind, definition in await session.execute(statement)
        )

    async def stored_record(self, title_id: int, version: str = RecordVersionShortcut.ALL_TIME) -> StoredRecord | None:
        session = self._active_session()
        standing = await title_standing(session, title_id=title_id, version=version)
        if standing is None:
            return None
        category = (standing.version_id, standing.category)
        memberships = await category_memberships(
            session, frozenset({category}), {standing.category: standing.category_id}
        )
        membership = memberships.get(category)
        return StoredRecord(
            record_id=title_id,
            catalogue_name=standing.catalogue_name,
            kind=standing.build_kind,
            criterion=standing.criterion,
            version_id=standing.version_id,
            category=standing.category,
            holder_build_ids=standing.holder_build_ids,
            gaps=standing.outcome.gaps,
            member_build_ids=tuple(membership.build_ids) if membership else (),
            frontier=standing.outcome.frontier,
        )

    async def list_drift(self, *, selector: PageSelector = FIRST_PAGE, page_size: int) -> Page[RecordDrift]:
        order = KeysetOrder("newest", RecordDriftRow.id, RecordDriftRow.id, descending=True)
        page = await order.page(
            self._active_session(),
            select(RecordDriftRow, RecordDefinition).outerjoin(
                RecordDefinition, RecordDefinition.id == RecordDefinition.latest_id(RecordDriftRow.record_id)
            ),
            selector,
            page_size=page_size,
            total=await self._active_session().scalar(select(func.count()).select_from(RecordDriftRow)) or 0,
        )
        return replace(
            page,
            items=tuple(
                RecordDrift(
                    id=row.id,
                    record_id=row.record_id,
                    version_id=row.version_id,
                    catalogue_name=definition.catalogue_name if definition else None,
                    run_id=row.run_id,
                    detected_at=row.detected_at.to_stdlib(),
                    published=row.published,
                    computed=row.computed,
                )
                for row, definition in page.items
            ),
        )
