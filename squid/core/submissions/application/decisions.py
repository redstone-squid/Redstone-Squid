"""Staff decisions on submitted builds and edits, and their withdrawal by the submitter."""

from typing import Literal, Protocol
from uuid import UUID

from squid.core.actors import Actor
from squid.core.auth.application.viewer import ViewerQueries
from squid.core.builds.application.edits import BUILD_STATUS_EDIT, build_target
from squid.core.builds.application.ports import BuildRepository
from squid.core.builds.application.services import BuildService
from squid.core.builds.domain import BuildStatus
from squid.core.builds.errors import BuildRevisionMismatchError
from squid.core.edits.application import EditRunner
from squid.core.edits.domain import EditCommand, EditValues, Revision
from squid.core.errors import NotFoundError
from squid.core.permissions.application.ports import PermissionUnitOfWork
from squid.core.permissions.application.services import PermissionService
from squid.core.permissions.domain.catalogue import (
    BUILD_SUBMISSION_APPROVE,
    BUILD_SUBMISSION_CREATE,
    BUILD_SUBMISSION_REJECT,
)
from squid.core.submissions.application.reviews import SubmissionDetail, SubmissionReviewRepository
from squid.core.submissions.errors import SubmissionNotPendingError
from squid.core.unit_of_work import UnitOfWorkFactory
from squid.core.voting.domain import BuildEditVoteTarget, VoteSessionResult, VoteSessionSnapshot


class ReviewBuilds(BuildRepository, Protocol):
    async def lock_id(self, build_id: int) -> None: ...


class ReviewVotes(Protocol):
    async def lock_id(self, vote_session_id: int) -> None: ...

    async def get(self, vote_session_id: int) -> VoteSessionSnapshot | None: ...

    async def close(self, vote_session_id: int) -> object | None: ...

    async def decide(self, vote_session_id: int, result: VoteSessionResult) -> object | None: ...


class ReviewUnitOfWork(PermissionUnitOfWork, Protocol):
    @property
    def builds(self) -> ReviewBuilds: ...

    @property
    def votes(self) -> ReviewVotes: ...

    @property
    def submission_reviews(self) -> SubmissionReviewRepository: ...


class SubmissionReviews:
    def __init__(
        self,
        views: ViewerQueries,
        edits: EditRunner,
        uow_factory: UnitOfWorkFactory[ReviewUnitOfWork],
        permissions: PermissionService,
        *,
        builds: BuildService,
        actor: Actor,
    ) -> None:
        self._actor = actor
        self._views = views
        self._edits = edits
        self._builds = builds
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
        """Approve or reject the candidate revision the reviewer was shown.

        A new build's decision is an undoable status edit at `revision`. An edit's decision
        closes its review vote with that result regardless of the tally; approving also writes
        the change, exactly as voters saw it, in the same transaction.

        Raises:
            RevisionConflictError: A new build moved past `revision`.
            BuildRevisionMismatchError: An edit's base revision is not `revision`.
            SubmissionNotPendingError: The edit was already decided, or no longer applies.
        """
        detail = await self._views.submission(submission_id)
        if detail.submission.kind == "edit":
            await self._decide_edit(detail, revision, decision, feedback)
            return await self._views.submission(submission_id)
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

    async def _decide_edit(
        self, detail: SubmissionDetail, revision: int, decision: Literal["approve", "reject"], feedback: str | None
    ) -> None:
        build_id, vote_id = detail.submission.build_id, detail.vote_session_id
        if vote_id is None:
            raise SubmissionNotPendingError
        async with self._uow_factory() as uow:
            node = BUILD_SUBMISSION_APPROVE if decision == "approve" else BUILD_SUBMISSION_REJECT
            await self._permissions.require(self._actor, node, uow=uow)
            # The same order as withdrawal and vote closure: build, then vote, then submission.
            await uow.builds.lock_id(build_id)
            await uow.votes.lock_id(vote_id)
            vote = await uow.votes.get(vote_id)
            if vote is None or not vote.is_open or not isinstance(vote.target, BuildEditVoteTarget):
                raise SubmissionNotPendingError
            if vote.target.revision != revision:
                raise BuildRevisionMismatchError(build_id, expected=revision, current=vote.target.revision)
            if decision == "reject":
                await uow.votes.decide(vote_id, VoteSessionResult.DENIED)
                await uow.submission_reviews.set_feedback(build_id, feedback, edit_vote_id=vote_id)
            else:
                # Closed first, so the worker that applies approved votes finds the build
                # already moved and leaves it alone.
                await uow.votes.decide(vote_id, VoteSessionResult.APPROVED)
                if not await self._builds.write_reviewed_edit(
                    uow, vote.target, author_account_id=vote.author_account_id, vote_id=vote_id
                ):
                    raise SubmissionNotPendingError
            await uow.commit()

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
