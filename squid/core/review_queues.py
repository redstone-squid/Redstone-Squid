"""Permission-gated review queues and catalogue accuracy reports."""

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Literal, Protocol, override

from sqlalchemy import BigInteger, ForeignKey, Index, String, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import Mapped, mapped_column

from squid.core.actors import ActingContext
from squid.core.builds.application import BuildQueryService
from squid.core.errors import AuthorizationError, NotFoundError, ValidationError
from squid.core.pagination import ChronologicalSort, PageSelector
from squid.core.permissions.application import PermissionService
from squid.core.permissions.domain.catalogue import (
    BUILD_SUBMISSION_EDIT,
    BUILD_SUBMISSION_VIEW_PENDING,
    REPORT_LIST,
    REPORT_RESOLVE,
    REPORT_SUBMIT,
    TAG_PROPOSAL_LIST,
)
from squid.core.permissions.domain.models import PermissionNode
from squid.core.persistence.base import Base
from squid.core.records.application import PublicRecordQueryService
from squid.core.submissions.application.recalculation import RecalculationProposalService
from squid.core.submissions.application.recalculation_values import (
    RecalculationProposalFilters,
    RecalculationProposalSort,
    RecalculationProposalStatus,
)
from squid.core.tags.application import TagService
from squid.core.tags.domain import TagModerationStatus
from squid.core.voting.application import VoteService
from squid.core.voting.domain import BuildEditVoteTarget, BuildVoteTarget, ReviewFilters, ReviewSort, VoteStatus


@dataclass(frozen=True, slots=True)
class ReviewQueue(ABC):
    """A grantable queue with a workflow-specific pending item query."""

    key: str
    pending_path: str
    read: PermissionNode
    submit: PermissionNode | None = None
    submit_path: str | None = None

    async def items(
        self, sources: QueueSources, offset: int, limit: int, *, context: ActingContext
    ) -> list[ReviewItem]:
        await sources.permissions.require(context.effective, self.read)
        return await self._pending(sources, offset, limit, context=context)

    @abstractmethod
    async def _pending(
        self, sources: QueueSources, offset: int, limit: int, *, context: ActingContext
    ) -> list[ReviewItem]: ...


class CatalogueReport(Base, kw_only=True):
    """A reported catalogue inaccuracy, retained after review."""

    __tablename__ = "catalogue_reports"
    __table_args__ = (Index("catalogue_reports_pending_idx", "resolved", "id"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, init=False)
    target: Mapped[str] = mapped_column(String(10))
    target_id: Mapped[int] = mapped_column(BigInteger)
    reason: Mapped[str] = mapped_column(String(2000))
    reporter_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("accounts.id", ondelete="SET NULL"))
    reviewer_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("accounts.id", ondelete="SET NULL"), default=None
    )
    resolved: Mapped[bool] = mapped_column(default=False)


class CatalogueReports:
    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        permissions: PermissionService,
        builds: BuildQueryService,
        records: PublicRecordQueryService,
    ) -> None:
        self.sessions = sessions
        self.permissions = permissions
        self.builds = builds
        self.records = records

    async def submit(
        self, target: Literal["record", "build"], target_id: int, reason: str, *, context: ActingContext
    ) -> int:
        actor = context.effective
        if actor.linked_account_id is None:
            raise AuthorizationError
        await self.permissions.require(actor, REPORT_SUBMIT)
        reason = reason.strip()
        if not 0 < len(reason) <= 2000:
            raise ValidationError
        if target == "build":
            await self.builds.get_public(target_id, context=context)
        elif await self.records.get(target_id, context=context) is None:
            raise NotFoundError
        async with self.sessions.begin() as session:
            report = CatalogueReport(
                target=target, target_id=target_id, reason=reason, reporter_id=actor.linked_account_id
            )
            session.add(report)
            await session.flush()
            return report.id

    async def pending(
        self, after: int, limit: int, *, offset: int = 0, context: ActingContext
    ) -> list[CatalogueReport]:
        await self.permissions.require(context.effective, REPORT_LIST)
        async with self.sessions() as session:
            query = select(CatalogueReport).where(CatalogueReport.resolved.is_(False), CatalogueReport.id > after)
            return list(await session.scalars(query.order_by(CatalogueReport.id).offset(offset).limit(limit)))

    async def resolve(self, report_id: int, *, context: ActingContext) -> None:
        actor = context.effective
        if actor.linked_account_id is None:
            raise AuthorizationError
        await self.permissions.require(actor, REPORT_RESOLVE)
        async with self.sessions.begin() as session:
            query = update(CatalogueReport).where(CatalogueReport.id == report_id, CatalogueReport.resolved.is_(False))
            if (
                await session.scalar(
                    query.values(resolved=True, reviewer_id=actor.linked_account_id).returning(CatalogueReport.id)
                )
                is None
            ):
                raise NotFoundError


@dataclass(frozen=True, slots=True)
class ReviewItem:
    """A pending decision and the catalogue entry or proposal it concerns."""

    id: str
    subject: str
    subject_id: str
    description: str | None = None


class QueueSources(Protocol):
    @property
    def permissions(self) -> PermissionService: ...
    @property
    def votes(self) -> VoteService: ...
    @property
    def submission_recalculations(self) -> RecalculationProposalService: ...
    @property
    def tags(self) -> TagService: ...
    @property
    def catalogue_reports(self) -> CatalogueReports: ...


class BuildReviewQueue(ReviewQueue):
    @override
    async def _pending(
        self, sources: QueueSources, offset: int, limit: int, *, context: ActingContext
    ) -> list[ReviewItem]:
        votes = await sources.votes.list_reviews(
            ReviewFilters(statuses=(VoteStatus.OPEN,)),
            sort=ReviewSort.OLDEST,
            selector=PageSelector(offset=offset),
            page_size=limit,
            context=context,
        )
        return [
            ReviewItem(str(vote.id), "build", str(vote.target.build_id))
            for vote in votes.items
            if isinstance(vote.target, BuildVoteTarget | BuildEditVoteTarget)
        ]


class RecalculationQueue(ReviewQueue):
    @override
    async def _pending(
        self, sources: QueueSources, offset: int, limit: int, *, context: ActingContext
    ) -> list[ReviewItem]:
        proposals = await sources.submission_recalculations.list_page(
            RecalculationProposalFilters(statuses=(RecalculationProposalStatus.PENDING,)),
            sort=RecalculationProposalSort.OLDEST,
            selector=PageSelector(offset=offset),
            page_size=limit,
            context=context,
        )
        return [
            ReviewItem(str(row.id), "build", str(row.build_id))
            if row.build_id is not None
            else ReviewItem(str(row.id), "message", str(row.source_message_id))
            for row in proposals.items
        ]


class TagProposalQueue(ReviewQueue):
    @override
    async def _pending(
        self, sources: QueueSources, offset: int, limit: int, *, context: ActingContext
    ) -> list[ReviewItem]:
        tags = await sources.tags.proposal_page(
            TagModerationStatus.PENDING,
            context=context,
            sort=ChronologicalSort.OLDEST,
            selector=PageSelector(offset=offset),
            page_size=limit,
        )
        return [
            ReviewItem(str(tag.definition.id), "tag", str(tag.definition.id), tag.definition.display_name)
            for tag in tags.items
        ]


class CatalogueReportQueue(ReviewQueue):
    @override
    async def _pending(
        self, sources: QueueSources, offset: int, limit: int, *, context: ActingContext
    ) -> list[ReviewItem]:
        reports = await sources.catalogue_reports.pending(0, limit, offset=offset, context=context)
        return [ReviewItem(str(report.id), report.target, str(report.target_id), report.reason) for report in reports]


REVIEW_QUEUES = (
    BuildReviewQueue("builds", "/v1/vote-sessions?status=open&sort=oldest", BUILD_SUBMISSION_VIEW_PENDING),
    RecalculationQueue("corrections", "/v1/submissions/revisions?status=pending&sort=oldest", BUILD_SUBMISSION_EDIT),
    TagProposalQueue("tags", "/v1/tags/proposals?status=pending", TAG_PROPOSAL_LIST),
    CatalogueReportQueue(
        "reports", "/v1/review-queues/reports", REPORT_LIST, REPORT_SUBMIT, "/v1/review-queues/reports"
    ),
)
