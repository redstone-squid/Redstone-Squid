"""Staff decisions on submitted build revisions, and their withdrawal by the submitter."""

from typing import Literal, Protocol
from uuid import UUID

from squid.core.actors import Actor
from squid.core.auth.application.viewer import ViewerQueries
from squid.core.builds.application.edits import BUILD_STATUS_EDIT, build_target
from squid.core.builds.application.ports import BuildEditing
from squid.core.builds.domain import BuildStatus
from squid.core.builds.models import Build
from squid.core.edits.application import EditRunner
from squid.core.edits.domain import EditCommand, EditValues, Revision
from squid.core.errors import AuthorizationError, NotFoundError
from squid.core.permissions.application.ports import PermissionUnitOfWork
from squid.core.permissions.application.services import PermissionService
from squid.core.permissions.domain.catalogue import BUILD_SUBMISSION_CREATE
from squid.core.submissions.application.reviews import SubmissionDetail, SubmissionReviewRepository
from squid.core.submissions.errors import SubmissionNotPendingError
from squid.core.unit_of_work import UnitOfWorkFactory


class WithdrawalBuilds(BuildEditing, Protocol):
    async def lock_id(self, build_id: int) -> None: ...

    async def get_for_update(self, build_id: int) -> Build | None: ...

    async def reject(self, build: Build) -> None: ...


class WithdrawalVotes(Protocol):
    async def lock_id(self, vote_session_id: int) -> None: ...

    async def close(self, vote_session_id: int) -> object | None: ...


class WithdrawalUnitOfWork(PermissionUnitOfWork, Protocol):
    @property
    def builds(self) -> WithdrawalBuilds: ...

    @property
    def votes(self) -> WithdrawalVotes: ...

    @property
    def submission_reviews(self) -> SubmissionReviewRepository: ...


class SubmissionReviews:
    def __init__(
        self,
        views: ViewerQueries,
        edits: EditRunner,
        uow_factory: UnitOfWorkFactory[WithdrawalUnitOfWork],
        permissions: PermissionService,
        *,
        actor: Actor,
    ) -> None:
        self._actor = actor
        self._views = views
        self._edits = edits
        self._uow_factory = uow_factory
        self._permissions = permissions

    async def decide(
        self,
        submission_id: UUID,
        revision: int,
        decision: Literal["approve", "reject"],
        feedback: str | None,
        operation_id: UUID,
    ) -> SubmissionDetail:
        detail = await self._views.submission(submission_id)
        if detail.submission.kind != "new_build":
            raise AuthorizationError
        status = BuildStatus.APPROVED if decision == "approve" else BuildStatus.REJECTED
        await self._edits.execute(
            EditCommand(
                BUILD_STATUS_EDIT,
                (Revision(build_target(detail.submission.build_id), revision),),
                EditValues.of({"submission_status": status.value, "feedback": feedback}),
                operation_id,
            )
        )
        return await self._views.submission(submission_id)

    async def withdraw(self, submission_id: UUID) -> SubmissionDetail:
        """Cancel the caller's own pending submission.

        An edit closes its review vote without a decision. A new build also closes
        its vote, and the build becomes rejected so it leaves every pending list;
        the submitter and credited creators get no rejection notice. Staff can
        still undo that status change, which puts the submission back in review.

        Raises:
            NotFoundError: The submission does not exist or is not the caller's.
            SubmissionNotPendingError: It was already decided, cancelled, or stale.
        """
        account_id = self._actor.require_account_id()
        async with self._uow_factory() as uow:
            await self._permissions.require(self._actor, BUILD_SUBMISSION_CREATE, uow=uow)
            target = await uow.submission_reviews.target(submission_id, account_id)
            if target is None:
                raise NotFoundError
            build_id, vote_id = target
            # Moderation and vote closure lock their targets before decision triggers touch the submission.
            await uow.builds.lock_id(build_id)
            if vote_id is not None:
                await uow.votes.lock_id(vote_id)
            await uow.submission_reviews.cancel_pending(submission_id, account_id)
            if vote_id is not None:
                if await uow.votes.close(vote_id) is None:
                    raise SubmissionNotPendingError
            else:
                build = await uow.builds.get_for_update(build_id)
                if build is None or build.submission_status is not BuildStatus.PENDING:
                    raise SubmissionNotPendingError
                # Moving the revision also closes the build's open review vote as cancelled.
                async with uow.builds.editing(actor=account_id, source="submission_withdrawal", operation="moderation"):
                    await uow.builds.reject(build)
            await uow.commit()
        return await self._views.submission(submission_id)
