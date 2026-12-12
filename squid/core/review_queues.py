"""Permission-gated review queues."""

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Protocol, override

import anyio

from squid.core.accounts.application import AccountService
from squid.core.actors import Actor
from squid.core.builds.application import BuildCompatibilityService, BuildQueryService
from squid.core.builds.application.queries import PublicBuildSummary
from squid.core.pagination import FIRST_PAGE, ChronologicalSort, Page, PageSelector
from squid.core.permissions.application import PermissionService
from squid.core.permissions.domain.catalogue import (
    ACCOUNT_CLAIM_LIST,
    BUILD_SUBMISSION_EDIT,
    BUILD_SUBMISSION_VIEW_PENDING,
    REPORT_LIST,
    REPORT_SUBMIT,
    TAG_PROPOSAL_LIST,
)
from squid.core.permissions.domain.models import PermissionNode
from squid.core.reports.application import CatalogueReports
from squid.core.submissions.application.drafts import SubmissionDraftService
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
        self, sources: QueueSources, selector: PageSelector, page_size: int, *, actor: Actor
    ) -> Page[ReviewItem]:
        await sources.permissions.require(actor, self.read)
        return await self._pending(sources, selector, page_size)

    @abstractmethod
    async def _pending(self, sources: QueueSources, selector: PageSelector, page_size: int) -> Page[ReviewItem]: ...


@dataclass(frozen=True, slots=True)
class ReviewItem:
    """A pending decision and the catalogue entry or proposal it concerns."""

    id: str
    subject: str
    subject_id: str
    description: str | None = None
    build: PublicBuildSummary | None = None


class QueueSources(Protocol):
    @property
    def build_queries(self) -> BuildQueryService: ...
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
    def build_compatibility(self) -> BuildCompatibilityService: ...
    @property
    def submission_drafts(self) -> SubmissionDraftService: ...
    @property
    def accounts(self) -> AccountService: ...


class BuildReviewQueue(ReviewQueue):
    @override
    async def _pending(self, sources: QueueSources, selector: PageSelector, page_size: int) -> Page[ReviewItem]:
        votes = await sources.votes.list_reviews(
            ReviewFilters(statuses=(VoteStatus.OPEN,)),
            sort=ReviewSort.OLDEST,
            selector=selector,
            page_size=page_size,
        )
        items = (
            ReviewItem(str(vote.id), "build", str(vote.target.build_id))
            for vote in votes.items
            if isinstance(vote.target, BuildVoteTarget | BuildEditVoteTarget)
        )
        return Page(tuple(items), votes.total, votes.next, votes.prev)


class RecalculationQueue(ReviewQueue):
    @override
    async def _pending(self, sources: QueueSources, selector: PageSelector, page_size: int) -> Page[ReviewItem]:
        proposals = await sources.submission_recalculations.list_page(
            RecalculationProposalFilters(statuses=(RecalculationProposalStatus.PENDING,)),
            sort=RecalculationProposalSort.OLDEST,
            selector=selector,
            page_size=page_size,
        )
        items = (
            ReviewItem(str(row.id), "build", str(row.build_id))
            if row.build_id is not None
            else ReviewItem(str(row.id), "message", str(row.source_message_id))
            for row in proposals.items
        )
        return Page(tuple(items), proposals.total, proposals.next, proposals.prev)


class DraftAttentionQueue(ReviewQueue):
    @override
    async def _pending(self, sources: QueueSources, selector: PageSelector, page_size: int) -> Page[ReviewItem]:
        drafts = await sources.submission_drafts.attention_inbox(selector=selector, page_size=page_size)
        items = (ReviewItem(str(draft.snapshot.id), "draft", str(draft.snapshot.id)) for draft in drafts.items)
        return Page(tuple(items), drafts.total, drafts.next, drafts.prev)


class TagProposalQueue(ReviewQueue):
    @override
    async def _pending(self, sources: QueueSources, selector: PageSelector, page_size: int) -> Page[ReviewItem]:
        tags = await sources.tags.proposal_page(
            TagModerationStatus.PENDING,
            sort=ChronologicalSort.OLDEST,
            selector=selector,
            page_size=page_size,
        )
        items = (
            ReviewItem(str(tag.definition.id), "tag", str(tag.definition.id), tag.definition.display_name)
            for tag in tags.items
        )
        return Page(tuple(items), tags.total, tags.next, tags.prev)


class CatalogueReportQueue(ReviewQueue):
    @override
    async def _pending(self, sources: QueueSources, selector: PageSelector, page_size: int) -> Page[ReviewItem]:
        groups = await sources.catalogue_reports.open_groups(selector, page_size)
        items = []
        for group in groups.items:
            subject, subject_id = (
                ("build", group.build_id) if group.build_id is not None else ("record", group.record_id)
            )
            items.append(ReviewItem(f"{subject_id}:{group.kind}", subject, str(subject_id), group.kind.value))
        return Page(tuple(items), groups.total, groups.next, groups.prev)


class VersionResultQueue(ReviewQueue):
    @override
    async def _pending(self, sources: QueueSources, selector: PageSelector, page_size: int) -> Page[ReviewItem]:
        pending_results_page = await sources.build_compatibility.page_pending(selector, page_size)
        summaries_by_build_id = {
            summary.id: summary
            for summary in await sources.build_queries.get_summaries(
                [pending_result.build_id for pending_result in pending_results_page.items]
            )
        }
        items = tuple(
            ReviewItem(
                f"{pending_result.build_id}:{pending_result.version}",
                "build",
                str(pending_result.build_id),
                pending_result.version,
                summaries_by_build_id.get(pending_result.build_id),
            )
            for pending_result in pending_results_page.items
        )
        return Page(items, pending_results_page.total, pending_results_page.next, pending_results_page.prev)


class CreditClaimQueue(ReviewQueue):
    @override
    async def _pending(self, sources: QueueSources, selector: PageSelector, page_size: int) -> Page[ReviewItem]:
        claims = await sources.accounts.claim_review_page(selector=selector, page_size=page_size)
        items = (
            ReviewItem(str(row.claim.id), "claim", str(row.claim.id), row.claimant.display_name) for row in claims.items
        )
        return Page(tuple(items), claims.total, claims.next, claims.prev)


REVIEW_QUEUES = (
    BuildReviewQueue("builds", "/v1/vote-sessions?status=open&sort=oldest", BUILD_SUBMISSION_VIEW_PENDING),
    DraftAttentionQueue("attention", "/v1/submissions/inbox?sort=oldest", BUILD_SUBMISSION_EDIT),
    RecalculationQueue("corrections", "/v1/submissions/revisions?status=pending&sort=oldest", BUILD_SUBMISSION_EDIT),
    TagProposalQueue("tags", "/v1/tags/proposals?status=pending", TAG_PROPOSAL_LIST),
    VersionResultQueue("versions", "/v1/review-queues/versions/items", BUILD_SUBMISSION_EDIT),
    CatalogueReportQueue(
        "reports", "/v1/review-queues/reports", REPORT_LIST, REPORT_SUBMIT, "/v1/review-queues/reports"
    ),
    CreditClaimQueue("claims", "/v1/claims?sort=oldest", ACCOUNT_CLAIM_LIST),
)


async def pending_total(sources: QueueSources, actor: Actor) -> int | None:
    """Count the items waiting in every queue `actor` can read, or None when they can read none."""
    allowed = (await sources.permissions.check(actor, *{queue.read for queue in REVIEW_QUEUES})).allowed_nodes
    readable = [queue for queue in REVIEW_QUEUES if queue.read.name in allowed]
    if not readable:
        return None
    totals: list[int] = []

    async def count(queue: ReviewQueue) -> None:
        totals.append((await queue.items(sources, FIRST_PAGE, 1, actor=actor)).total)

    async with anyio.create_task_group() as group:
        for queue in readable:
            group.start_soon(count, queue)
    return sum(totals)
