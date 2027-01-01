"""Account-scoped reads for browser sessions and detail pages."""

from dataclasses import dataclass, replace
from typing import Protocol
from uuid import UUID

from squid.core.accounts.domain.profiles import CreatorViewer
from squid.core.actors import Actor
from squid.core.builds.models import Build
from squid.core.errors import NotFoundError
from squid.core.notifications.domain import RECORD_SCOPE_PATTERN, SubscriptionKind, SubscriptionTarget
from squid.core.pagination import Page, PageSelector
from squid.core.permissions.application.ports import PermissionUnitOfWork
from squid.core.permissions.application.services import PermissionService
from squid.core.permissions.domain.catalogue import (
    ACCOUNT_SELF_READ,
    BUILD_SUBMISSION_APPROVE,
    BUILD_SUBMISSION_DISCUSS,
    BUILD_SUBMISSION_REJECT,
    BUILD_SUBMISSION_VIEW_PENDING,
)
from squid.core.permissions.domain.models import NodeScope
from squid.core.submissions.application.reviews import (
    ALL_SUBMISSIONS,
    PortfolioBuild,
    ReviewedSubmission,
    ReviewView,
    SubmissionDetail,
    SubmissionListFilters,
    SubmissionSummary,
)
from squid.core.unit_of_work import UnitOfWorkFactory


@dataclass(frozen=True)
class SessionUser:
    id: UUID
    """The account's public ID."""

    name: str | None
    avatar_url: str | None
    """The avatar they chose for their profile, or else their Discord avatar. Only they see the
    latter, since they did not choose to publish it."""

    time_zone: str | None = None
    """The IANA zone they chose to see times in."""


@dataclass(frozen=True)
class SessionCounts:
    unread_notifications: int
    drafts: int
    drafts_needing_attention: int
    review_queue: int | None
    """Items people wait on in the review queues the viewer can read; None when they can read none.

    `ViewerRepository.session` leaves it None; the review queues fill it in.
    """
    review_queues: dict[str, int] | None = None


@dataclass(frozen=True)
class ViewerBallot:
    vote_session_id: int
    option_id: str


class ViewerRepository(Protocol):
    async def portfolio(self, account_id: int, selector: PageSelector, page_size: int) -> Page[PortfolioBuild]: ...
    async def submissions(
        self,
        account_id: int | None,
        selector: PageSelector,
        page_size: int,
        *,
        filters: SubmissionListFilters = ALL_SUBMISSIONS,
    ) -> Page[SubmissionSummary]: ...
    async def reviewed_submissions(
        self, view: ReviewView, selector: PageSelector, page_size: int, *, replies: bool
    ) -> Page[ReviewedSubmission]: ...
    async def submission(
        self, identifier: UUID, owner: int | None, review_session_id: int | None = None
    ) -> SubmissionDetail | None: ...
    async def is_voted_on(self, build_id: int) -> bool: ...
    async def session(self, account_id: int, *, staff: bool) -> tuple[SessionUser, SessionCounts]: ...
    async def build_state(self, account_id: int, build: Build) -> tuple[dict[UUID, int], ViewerBallot | None]: ...
    async def subscription(self, account_id: int, target: SubscriptionTarget) -> int | None: ...
    async def creator(self, account_id: int, public_id: UUID) -> CreatorViewer: ...


class ViewerUnitOfWork(PermissionUnitOfWork, Protocol):
    @property
    def viewer(self) -> ViewerRepository: ...


class ViewerQueries:
    def __init__(
        self,
        uow_factory: UnitOfWorkFactory[ViewerUnitOfWork],
        permissions: PermissionService,
        *,
        actor: Actor,
    ):
        self._actor = actor
        self._uow_factory = uow_factory
        self._permissions = permissions

    async def _reader(self, uow: ViewerUnitOfWork) -> int:
        account_id = self._actor.require_account_id()
        await self._permissions.require(self._actor, ACCOUNT_SELF_READ, uow=uow)
        return account_id

    async def portfolio(self, selector: PageSelector, page_size: int) -> Page[PortfolioBuild]:
        async with self._uow_factory() as uow:
            return await uow.viewer.portfolio(await self._reader(uow), selector, page_size)

    async def submissions(
        self, selector: PageSelector, page_size: int, *, filters: SubmissionListFilters = ALL_SUBMISSIONS
    ) -> Page[SubmissionSummary]:
        async with self._uow_factory() as uow:
            return await uow.viewer.submissions(await self._reader(uow), selector, page_size, filters=filters)

    async def reviewed_submissions(
        self, view: ReviewView, selector: PageSelector, page_size: int
    ) -> Page[ReviewedSubmission]:
        """List everyone's submissions: open ones oldest first, the rest newest first.

        A reply on a decided submission is open too, for those who may answer it.
        """
        async with self._uow_factory() as uow:
            await self._permissions.require(self._actor, BUILD_SUBMISSION_VIEW_PENDING, uow=uow)
            replies = (await self._permissions.check(self._actor, BUILD_SUBMISSION_DISCUSS, uow=uow)).allowed
            return await uow.viewer.reviewed_submissions(view, selector, page_size, replies=replies)

    async def submission(self, identifier: UUID, *, review_session_id: int | None = None) -> SubmissionDetail:
        """Read a submission as its submitter, a reviewer, or anyone while its review vote is open.

        Raises:
            NotFoundError: It does not exist, or the caller is none of these.
        """
        async with self._uow_factory() as uow:
            owner = await self._reader(uow)
            allowed = await self._permissions.check(
                self._actor,
                BUILD_SUBMISSION_VIEW_PENDING,
                BUILD_SUBMISSION_APPROVE,
                BUILD_SUBMISSION_REJECT,
                uow=uow,
            )
            detail = await uow.viewer.submission(
                identifier,
                None if BUILD_SUBMISSION_VIEW_PENDING.name in allowed.allowed_nodes else owner,
                review_session_id,
            )
            if detail is None:
                raise NotFoundError
            # A new build is decided at its reviewed revision, even while its author owes changes that
            # staff may have made themselves. An edit is decided by closing its open vote.
            can_decide = (
                not detail.as_voter
                and review_session_id is None
                and (
                    bool(detail.reviewed_facts) and detail.submission.status in ("pending", "changes_requested")
                    if detail.submission.kind == "new_build"
                    else detail.vote_session_id is not None and detail.submission.status == "pending"
                )
            )
            return replace(
                detail,
                can_approve=can_decide and BUILD_SUBMISSION_APPROVE.name in allowed.allowed_nodes,
                can_reject=can_decide and BUILD_SUBMISSION_REJECT.name in allowed.allowed_nodes,
            )

    async def may_vote_on(self, build_id: int) -> bool:
        """Whether the caller may see an unapproved build because its review vote is open to them."""
        async with self._uow_factory() as uow:
            await self._reader(uow)
            return await uow.viewer.is_voted_on(build_id)

    async def session(self) -> tuple[SessionUser, SessionCounts, tuple[str, ...]]:
        async with self._uow_factory() as uow:
            account_id = await self._reader(uow)
            nodes = (node for node in self._permissions.catalogue.values() if node.scope == NodeScope.GLOBAL)
            allowed = (await self._permissions.check(self._actor, *nodes, uow=uow)).allowed_nodes
            user, counts = await uow.viewer.session(account_id, staff=BUILD_SUBMISSION_VIEW_PENDING.name in allowed)
            return user, counts, tuple(sorted(allowed))

    async def build_state(self, build: Build) -> tuple[dict[UUID, int], ViewerBallot | None]:
        async with self._uow_factory() as uow:
            return await uow.viewer.build_state(await self._reader(uow), build)

    async def record_subscription(self, record_id: int | None, version: str, version_id: int | None) -> int | None:
        """Keep moving aliases distinct from the fixed release they currently select."""
        if "." in version and version_id is not None:
            version = str(version_id)
        if record_id is None or RECORD_SCOPE_PATTERN.fullmatch(version) is None:
            return None
        return await self.subscription(
            SubscriptionTarget(SubscriptionKind.RECORD, record_id=record_id, record_scope=version)
        )

    async def subscription(self, target: SubscriptionTarget) -> int | None:
        """The caller's enabled follow of a target, if any."""
        async with self._uow_factory() as uow:
            return await uow.viewer.subscription(await self._reader(uow), target)

    async def creator(self, public_id: UUID) -> CreatorViewer:
        async with self._uow_factory() as uow:
            return await uow.viewer.creator(await self._reader(uow), public_id)
