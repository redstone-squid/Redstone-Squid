"""Read retained decisions without loading the evidence used by pending review forms."""

from collections.abc import Callable
from typing import Any

from sqlalchemy import Select, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from squid.core.accounts.infrastructure.names import history_actors
from squid.core.accounts.models import AliasClaim, CreatorAlias
from squid.core.builds.domain import BuildStatus
from squid.core.builds.history_models import BuildHistoryEntry, BuildHistorySnapshot
from squid.core.builds.models import Build, BuildVersionReport
from squid.core.conversations.domain import Awaiting
from squid.core.conversations.infrastructure import CASE_SUBMISSION
from squid.core.conversations.models import Conversation
from squid.core.errors import NotFoundError
from squid.core.pagination import Page, PageSelector
from squid.core.persistence.paging import KeysetOrder
from squid.core.reports.infrastructure import visible_report
from squid.core.reports.models import CatalogueReport
from squid.core.review_queues import ReviewRecord
from squid.core.submissions.models.reviews import BuildSubmission
from squid.core.tags.models import TagReviewAction
from squid.core.versions.models import Version


class PostgresReviewArchive:
    def __init__(self, active_session: Callable[[], AsyncSession]):
        self._active_session = active_session

    async def page(
        self,
        queue: str,
        selector: PageSelector,
        page_size: int,
        *,
        viewer: int | None,
        all_builds: bool,
        waiting: bool,
        item: int | None,
    ) -> Page[ReviewRecord]:
        session = self._active_session()
        query: Select[*tuple[Any, ...]]
        match queue:
            case "claims":
                query = (
                    select(AliasClaim, CreatorAlias.name)
                    .join(CreatorAlias, CreatorAlias.id == AliasClaim.alias_id)
                    .where(AliasClaim.resolved_at.is_not(None))
                )
                order = KeysetOrder(queue, AliasClaim.resolved_at, AliasClaim.id, descending=True)
            case "reports":
                query = select(CatalogueReport).where(CatalogueReport.resolved_at.is_not(None))
                if not all_builds:
                    query = query.where(visible_report(viewer))
                order = KeysetOrder(queue, CatalogueReport.resolved_at, CatalogueReport.id, descending=True)
            case "cases":
                query = select(Conversation, BuildSubmission.id, BuildSubmission.decision).join(
                    BuildSubmission, CASE_SUBMISSION
                )
                if waiting:
                    query = query.where(Conversation.awaiting == Awaiting.AUTHOR)
                order = KeysetOrder(queue, Conversation.updated_at, Conversation.id, descending=True)
            case "issues":
                query = (
                    select(BuildHistoryEntry, BuildHistorySnapshot.build_revision)
                    .join(BuildHistorySnapshot, BuildHistorySnapshot.id == BuildHistoryEntry.after_state_id)
                    .join(Build, Build.id == BuildHistoryEntry.build_id)
                    .where(
                        BuildHistoryEntry.source.startswith("catalogue_issue_", autoescape=True),
                        Build.submission_status == BuildStatus.APPROVED,
                    )
                )
                order = KeysetOrder(queue, BuildHistoryEntry.recorded_at, BuildHistoryEntry.id, descending=True)
            case "versions":
                result = BuildVersionReport
                query = (
                    select(result, Version.edition, Version.label)
                    .join(Version, Version.id == result.version_id)
                    .where(
                        result.settled_at.is_not(None)
                        | (result.reviewer_id.is_not(None) & (result.status != "pending"))
                    )
                )
                order = KeysetOrder(
                    queue, func.coalesce(result.settled_at, result.reported_at), result.id, descending=True
                )
            case "tags":
                query = select(TagReviewAction)
                order = KeysetOrder(queue, TagReviewAction.created_at, TagReviewAction.id, descending=True)
            case _:
                raise NotFoundError
        if item is not None:
            query = query.where(order.id == item)
        total = await session.scalar(select(func.count()).select_from(query.subquery()))
        page = await order.page(session, query, selector, page_size=page_size, total=total or 0)
        rows = [row if isinstance(row, tuple) else (row,) for row in page.items]
        people: set[int] = set()
        for row, *_ in rows:
            match row:
                case AliasClaim():
                    people.add(row.account_id)
                    reviewer = row.resolved_by_account_id
                case BuildHistoryEntry():
                    reviewer = row.actor_account_id
                case Conversation():
                    continue
                case _:
                    reviewer = row.reviewer_id
            if reviewer is not None:
                people.add(reviewer)
        actors = await history_actors(session, people)
        visible: set[int] = set()
        if queue == "tags" and not all_builds:
            ids = {key for (action,) in rows for key in (*action.mapped, *action.failed)}
            visible = set(
                await session.scalars(
                    select(Build.id).where(Build.id.in_(ids), Build.submission_status == BuildStatus.APPROVED)
                )
            )

        def describe(row: Any, *details: Any) -> ReviewRecord:
            match row:
                case AliasClaim():
                    assert row.resolved_at is not None
                    approved = set(row.approved_credit_ids)
                    return ReviewRecord(
                        id=row.id,
                        outcome=row.status.value,
                        subject=details[0],
                        occurred_at=row.resolved_at.to_stdlib(),
                        participant=actors[row.account_id].name,
                        reviewer=actors.get(row.resolved_by_account_id or 0),
                        accepted=tuple(c["build_id"] for key, c in row.selected_credits.items() if key in approved),
                        declined=tuple(c["build_id"] for key, c in row.selected_credits.items() if key not in approved),
                    )
                case CatalogueReport():
                    assert row.resolved_at is not None
                    return ReviewRecord(
                        id=row.id,
                        outcome=row.status.value,
                        kind=row.kind.value,
                        note=row.note,
                        occurred_at=row.resolved_at.to_stdlib(),
                        build_id=row.build_id,
                        record_id=row.record_id,
                        reviewer=actors.get(row.reviewer_id or 0),
                        batch=str(row.resolution_id) if row.resolution_id else None,
                    )
                case Conversation():
                    return ReviewRecord(
                        id=row.id,
                        outcome=details[1],
                        submission_id=str(details[0]),
                        build_id=row.build_id,
                        occurred_at=row.updated_at.to_stdlib(),
                        kind=row.awaiting.value if row.awaiting else None,
                    )
                case BuildHistoryEntry():
                    return ReviewRecord(
                        id=row.id,
                        outcome=row.source.removeprefix("catalogue_issue_"),
                        occurred_at=row.recorded_at.to_stdlib(),
                        build_id=row.build_id,
                        revision=details[0],
                        reviewer=actors.get(row.actor_account_id or 0),
                    )
                case BuildVersionReport():
                    return ReviewRecord(
                        id=row.id,
                        outcome=row.status.value,
                        subject=" ".join(details),
                        build_id=row.build_id,
                        occurred_at=(row.settled_at or row.reported_at).to_stdlib(),
                        filed=row.settled_at is None,
                        reviewer=actors.get(row.reviewer_id or 0),
                        kind=row.outcome,
                        target=row.settlement,
                        batch=str(row.settlement_id) if row.settlement_id else None,
                    )
                case TagReviewAction():
                    return ReviewRecord(
                        id=row.id,
                        outcome=row.action,
                        subject=row.name,
                        kind=row.kind,
                        target=row.target,
                        reviewer=actors.get(row.reviewer_id or 0),
                        occurred_at=row.created_at.to_stdlib(),
                        accepted=tuple(key for key in row.mapped if all_builds or key in visible),
                        declined=tuple(key for key in row.failed if all_builds or key in visible),
                    )
                case _:
                    raise NotFoundError

        return Page(tuple(describe(*row) for row in rows), page.total, page.next, page.prev)
