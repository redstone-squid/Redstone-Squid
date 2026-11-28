"""Staff decisions on submitted build revisions, and their withdrawal by the submitter."""

from typing import Literal, Protocol
from uuid import UUID

from squid.core.actors import ActingContext, application_operation
from squid.core.auth.application.viewer import ViewerQueries
from squid.core.builds.application.edits import BUILD_STATUS_EDIT, build_target
from squid.core.builds.application.ports import BuildRepository
from squid.core.builds.domain import BuildStatus
from squid.core.edits.application import EditRunner
from squid.core.edits.domain import EditCommand, EditValues, Revision
from squid.core.errors import AuthorizationError, NotFoundError
from squid.core.permissions.application.ports import PermissionUnitOfWork
from squid.core.permissions.application.services import PermissionService
from squid.core.permissions.domain.catalogue import BUILD_SUBMISSION_CREATE
from squid.core.submissions.application.reviews import SubmissionDetail, SubmissionStatus
from squid.core.submissions.errors import SubmissionNotPendingError
from squid.core.submissions.models.reviews import BuildSubmission
from squid.core.unit_of_work import UnitOfWorkFactory
from squid.core.voting.application.ports import VoteRepository


class SubmissionBuilds(BuildRepository, Protocol):
    async def get_submission_for_update(self, submission_id: UUID) -> BuildSubmission | None: ...


class WithdrawalUnitOfWork(PermissionUnitOfWork, Protocol):
    @property
    def builds(self) -> SubmissionBuilds: ...

    @property
    def votes(self) -> VoteRepository: ...


class SubmissionReviews:
    def __init__(
        self,
        views: ViewerQueries,
        edits: EditRunner,
        uow_factory: UnitOfWorkFactory[WithdrawalUnitOfWork],
        permissions: PermissionService,
    ) -> None:
        self._views = views
        self._edits = edits
        self._uow_factory = uow_factory
        self._permissions = permissions

    @application_operation
    async def decide(
        self,
        submission_id: UUID,
        revision: int,
        decision: Literal["approve", "reject"],
        feedback: str | None,
        operation_id: UUID,
        *,
        context: ActingContext,
    ) -> SubmissionDetail:
        detail = await self._views.submission(submission_id, context=context)
        if detail.submission.kind != "new_build":
            raise AuthorizationError
        status = BuildStatus.APPROVED if decision == "approve" else BuildStatus.REJECTED
        await self._edits.execute(
            EditCommand(
                BUILD_STATUS_EDIT,
                (Revision(build_target(detail.submission.build_id), revision),),
                EditValues.of({"submission_status": status.value, "feedback": feedback}),
                operation_id,
            ),
            context=context,
        )
        return await self._views.submission(submission_id, context=context)

    @application_operation
    async def withdraw(self, submission_id: UUID, *, context: ActingContext) -> SubmissionDetail:
        """Cancel the caller's own pending submission.

        An edit closes its review vote without a decision. A new build also closes
        its vote, and the build becomes rejected so it leaves every pending list;
        the submitter and credited creators get no rejection notice. Staff can
        still undo that status change, which puts the submission back in review.

        Raises:
            NotFoundError: The submission does not exist or is not the caller's.
            SubmissionNotPendingError: It was already decided, cancelled, or stale.
        """
        account_id = context.effective.require_account_id()
        async with self._uow_factory() as uow:
            await self._permissions.require(context.effective, BUILD_SUBMISSION_CREATE, uow=uow)
            submission = await uow.builds.get_submission_for_update(submission_id)
            if submission is None or submission.submitter_account_id != account_id:
                raise NotFoundError
            if submission.decision != SubmissionStatus.PENDING:
                raise SubmissionNotPendingError
            # The decision triggers only touch pending submissions, so they keep this one cancelled.
            submission.decision = SubmissionStatus.CANCELLED
            if submission.edit_vote_id is not None:
                if await uow.votes.close(submission.edit_vote_id) is None:
                    raise SubmissionNotPendingError
            else:
                build = await uow.builds.get_for_update(submission.build_id)
                if build is None or build.submission_status is not BuildStatus.PENDING:
                    raise SubmissionNotPendingError
                # Moving the revision also closes the build's open review vote as cancelled.
                async with uow.builds.editing(actor=account_id, source="submission_withdrawal", operation="moderation"):
                    await uow.builds.reject(build)
            await uow.commit()
        return await self._views.submission(submission_id, context=context)
