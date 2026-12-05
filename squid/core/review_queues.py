"""Permission-gated review queues."""

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Protocol, override

from squid.core.actors import ActingContext
from squid.core.builds.application import BuildService
from squid.core.pagination import ChronologicalSort, PageSelector
from squid.core.permissions.application import PermissionService
from squid.core.permissions.domain.catalogue import (
    BUILD_SUBMISSION_EDIT,
    BUILD_SUBMISSION_VIEW_PENDING,
    REPORT_LIST,
    REPORT_SUBMIT,
    TAG_PROPOSAL_LIST,
)
from squid.core.permissions.domain.models import PermissionNode
from squid.core.reports.application import CatalogueReports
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
    @property
    def builds(self) -> BuildService: ...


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
        groups = await sources.catalogue_reports.open_groups(offset, limit, context=context)
        items = []
        for group in groups:
            subject, subject_id = (
                ("build", group.build_id) if group.build_id is not None else ("record", group.record_id)
            )
            items.append(ReviewItem(f"{subject_id}:{group.kind}", subject, str(subject_id), group.kind.value))
        return items


class VersionResultQueue(ReviewQueue):
    @override
    async def _pending(
        self, sources: QueueSources, offset: int, limit: int, *, context: ActingContext
    ) -> list[ReviewItem]:
        results = await sources.builds.pending_version_result_page(offset, limit, context=context)
        return [
            ReviewItem(f"{result.build_id}:{result.version}", "build", str(result.build_id), result.version)
            for result in results
        ]


REVIEW_QUEUES = (
    BuildReviewQueue("builds", "/v1/vote-sessions?status=open&sort=oldest", BUILD_SUBMISSION_VIEW_PENDING),
    RecalculationQueue("corrections", "/v1/submissions/revisions?status=pending&sort=oldest", BUILD_SUBMISSION_EDIT),
    TagProposalQueue("tags", "/v1/tags/proposals?status=pending", TAG_PROPOSAL_LIST),
    VersionResultQueue("versions", "/v1/review-queues/versions/items", BUILD_SUBMISSION_EDIT),
    CatalogueReportQueue(
        "reports", "/v1/review-queues/reports", REPORT_LIST, REPORT_SUBMIT, "/v1/review-queues/reports"
    ),
)
