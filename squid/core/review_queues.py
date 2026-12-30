"""Permission-gated review queues."""

from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol, override

import anyio

from squid.core.accounts.application import AccountService
from squid.core.actors import Actor
from squid.core.auth.application.viewer import ViewerQueries
from squid.core.builds.application import BuildCompatibilityService, BuildQueryService
from squid.core.builds.application.moderation import BuildModeration
from squid.core.builds.application.queries import PublicBuildSummary, private_build_submitter
from squid.core.builds.application.tag_review import TagReview
from squid.core.builds.domain.door_needs import MissingDoorFact
from squid.core.builds.history import HistoryActor
from squid.core.conversations.application import Conversations
from squid.core.errors import NotFoundError
from squid.core.pagination import FIRST_PAGE, Page, PageSelector
from squid.core.permissions.application import PermissionService
from squid.core.permissions.domain.catalogue import (
    ACCOUNT_CLAIM_LIST,
    BUILD_SUBMISSION_DISCUSS,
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
from squid.core.unit_of_work import ReadUnitOfWork, UnitOfWorkFactory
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
    backlog: bool = False
    """Whether nobody is waiting on it, so it stays out of the number of reviews due."""

    @property
    def history_path(self) -> str | None:
        match self.key:
            case "attention" | "sizes" | "submissions":
                return None
            case "builds":
                return "/v1/vote-sessions?status=closed&sort=decided"
            case "corrections":
                return "/v1/submissions/revisions?status=applied&status=expired&sort=decided"
            case _:
                return f"/v1/review-queues/{self.key}/history"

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
    needs: tuple[MissingDoorFact, ...] = ()
    """What the build lacks before it can hold records, most important first."""


@dataclass(frozen=True, slots=True, kw_only=True)
class ReviewRecord:
    """A read-only review result, with dates labeled separately when only filing time survives."""

    id: int
    outcome: str
    occurred_at: datetime
    filed: bool = False
    reviewer: HistoryActor | None = None
    subject: str | None = None
    participant: str | None = None
    build_id: int | None = None
    record_id: int | None = None
    submission_id: str | None = None
    revision: int | None = None
    batch: str | None = None
    note: str | None = None
    kind: str | None = None
    target: str | None = None
    accepted: tuple[int, ...] = ()
    declined: tuple[int, ...] = ()


class ReviewArchive(Protocol):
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
    ) -> Page[ReviewRecord]: ...


class ReviewReader(ReadUnitOfWork, Protocol):
    @property
    def review_archive(self) -> ReviewArchive: ...


@dataclass(frozen=True, slots=True)
class ReviewHistory:
    factory: UnitOfWorkFactory[ReviewReader]
    permissions: PermissionService
    actor: Actor

    async def page(
        self, queue: ReviewQueue, selector: PageSelector, page_size: int, *, waiting: bool, item: int | None
    ) -> Page[ReviewRecord]:
        if queue.history_path is None or queue.key in {"builds", "corrections"} or (waiting and queue.key != "cases"):
            raise NotFoundError
        await self.permissions.require(self.actor, queue.read)
        viewer = private_build_submitter(self.actor)
        all_builds = (await self.permissions.check(self.actor, BUILD_SUBMISSION_VIEW_PENDING)).allowed
        async with self.factory() as uow:
            return await uow.review_archive.page(
                queue.key, selector, page_size, viewer=viewer, all_builds=all_builds, waiting=waiting, item=item
            )


class QueueSources(Protocol):
    @property
    def viewer_queries(self) -> ViewerQueries: ...
    @property
    def build_moderation(self) -> BuildModeration: ...
    @property
    def build_queries(self) -> BuildQueryService: ...
    @property
    def permissions(self) -> PermissionService: ...
    @property
    def votes(self) -> VoteService: ...
    @property
    def submission_recalculations(self) -> RecalculationProposalService: ...
    @property
    def tag_review(self) -> TagReview: ...
    @property
    def catalogue_reports(self) -> CatalogueReports: ...
    @property
    def build_compatibility(self) -> BuildCompatibilityService: ...
    @property
    def submission_drafts(self) -> SubmissionDraftService: ...
    @property
    def accounts(self) -> AccountService: ...
    @property
    def conversations(self) -> Conversations: ...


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
        return votes.with_items(items)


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
        return proposals.with_items(items)


class DraftAttentionQueue(ReviewQueue):
    @override
    async def _pending(self, sources: QueueSources, selector: PageSelector, page_size: int) -> Page[ReviewItem]:
        drafts = await sources.submission_drafts.attention_inbox(selector=selector, page_size=page_size)
        items = (ReviewItem(str(draft.snapshot.id), "draft", str(draft.snapshot.id)) for draft in drafts.items)
        return drafts.with_items(items)


class TagNameQueue(ReviewQueue):
    @override
    async def _pending(self, sources: QueueSources, selector: PageSelector, page_size: int) -> Page[ReviewItem]:
        names = await sources.tag_review.page(selector, page_size)
        items = (ReviewItem(f"{row.kind}:{row.name}", row.kind, row.name, str(row.builds)) for row in names.items)
        return names.with_items(items)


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
        return groups.with_items(items)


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
        return pending_results_page.with_items(items)


class PendingSubmissionQueue(ReviewQueue):
    @override
    async def _pending(self, sources: QueueSources, selector: PageSelector, page_size: int) -> Page[ReviewItem]:
        page = await sources.viewer_queries.pending_submissions(selector, page_size)
        summaries = {
            summary.id: summary
            for summary in await sources.build_queries.get_summaries([row.build_id for row in page.items])
        }
        return page.with_items(
            ReviewItem(str(row.id), "submission", str(row.id), row.kind, summaries.get(row.build_id))
            for row in page.items
        )


class CaseQueue(ReviewQueue):
    """Case conversations whose author wrote or resubmitted last, so staff owe a reply."""

    @override
    async def _pending(self, sources: QueueSources, selector: PageSelector, page_size: int) -> Page[ReviewItem]:
        cases = await sources.conversations.waiting_on_staff(selector, page_size)
        summaries = {
            summary.id: summary
            for summary in await sources.build_queries.get_summaries([case.build_id for case in cases.items])
        }
        items = tuple(
            ReviewItem(
                str(case.submission_id),
                "submission",
                str(case.submission_id),
                "edit" if case.edit else "build",
                summaries.get(case.build_id),
            )
            for case in cases.items
        )
        return cases.with_items(items)


class CreditClaimQueue(ReviewQueue):
    @override
    async def _pending(self, sources: QueueSources, selector: PageSelector, page_size: int) -> Page[ReviewItem]:
        claims = await sources.accounts.claim_review_page(selector=selector, page_size=page_size)
        items = (ReviewItem(str(row.claim.id), "claim", str(row.claim.id), row.claimant.name) for row in claims.items)
        return claims.with_items(items)


class CatalogueIssues(ReviewQueue):
    @override
    async def _pending(self, sources: QueueSources, selector: PageSelector, page_size: int) -> Page[ReviewItem]:
        page = await sources.build_moderation.issues(selector, page_size)
        return page.with_items(ReviewItem(str(key), "build", str(key)) for key in page.items)


class DoorSizeQueue(ReviewQueue):
    @override
    async def _pending(self, sources: QueueSources, selector: PageSelector, page_size: int) -> Page[ReviewItem]:
        doors = await sources.build_moderation.door_needs(selector, page_size)
        summaries = {
            summary.id: summary
            for summary in await sources.build_queries.get_summaries([door.build_id for door in doors.items])
        }
        return doors.with_items(
            ReviewItem(
                str(door.build_id), "build", str(door.build_id), build=summaries.get(door.build_id), needs=door.needs
            )
            for door in doors.items
        )


REVIEW_QUEUES = (
    CatalogueIssues("issues", "/v1/review-queues/issues/items", BUILD_SUBMISSION_EDIT),
    BuildReviewQueue("builds", "/v1/vote-sessions?status=open&sort=oldest", BUILD_SUBMISSION_VIEW_PENDING),
    PendingSubmissionQueue("submissions", "/v1/review-queues/submissions/items", BUILD_SUBMISSION_VIEW_PENDING),
    CaseQueue("cases", "/v1/review-queues/cases/items", BUILD_SUBMISSION_DISCUSS),
    DraftAttentionQueue("attention", "/v1/submissions/inbox?sort=oldest", BUILD_SUBMISSION_EDIT),
    RecalculationQueue("corrections", "/v1/submissions/revisions?status=pending&sort=oldest", BUILD_SUBMISSION_EDIT),
    TagNameQueue("tags", "/v1/tags/review", TAG_PROPOSAL_LIST),
    VersionResultQueue("versions", "/v1/review-queues/versions/items", BUILD_SUBMISSION_EDIT),
    CatalogueReportQueue(
        "reports", "/v1/review-queues/reports", REPORT_LIST, REPORT_SUBMIT, "/v1/review-queues/reports"
    ),
    CreditClaimQueue("claims", "/v1/claims?sort=oldest", ACCOUNT_CLAIM_LIST),
    DoorSizeQueue("sizes", "/v1/review-queues/sizes/items", BUILD_SUBMISSION_EDIT, backlog=True),
)


async def pending_counts(sources: QueueSources, actor: Actor) -> dict[str, int]:
    """Count pending items by readable queue, including empty queues."""
    allowed = (await sources.permissions.check(actor, *{queue.read for queue in REVIEW_QUEUES})).allowed_nodes
    readable = [queue for queue in REVIEW_QUEUES if queue.read.name in allowed]
    totals: dict[str, int] = {}

    async def count(queue: ReviewQueue) -> None:
        totals[queue.key] = (await queue.items(sources, FIRST_PAGE, 1, actor=actor)).total

    async with anyio.create_task_group() as group:
        for queue in readable:
            group.start_soon(count, queue)
    return totals
