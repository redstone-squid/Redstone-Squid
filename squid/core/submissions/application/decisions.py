"""Staff decisions on submitted builds and edits, and their withdrawal by the submitter."""

from collections.abc import Sequence
from typing import Literal, Protocol
from uuid import UUID

from whenever import Instant

from squid.core.actors import Actor
from squid.core.auth.application.viewer import ViewerQueries
from squid.core.builds.application.edits import BUILD_STATUS_EDIT
from squid.core.builds.application.ports import BuildRepository, CreditDetailRepository
from squid.core.builds.application.services import BuildService
from squid.core.builds.domain import BuildStatus
from squid.core.builds.errors import BuildRevisionMismatchError
from squid.core.conversations.application import ConversationUnitOfWork, message_body
from squid.core.conversations.domain import EntryKind, EventKind, NewEntry, Subject
from squid.core.conversations.reasons import ReasonChoice, ReasonUse, check_reasons
from squid.core.edits.application import EditRunner
from squid.core.edits.domain import EditCommand, EditTarget, EditValues, Revision, RevisionConflictError
from squid.core.errors import NotFoundError, ValidationError
from squid.core.permissions.application.services import PermissionService
from squid.core.permissions.domain.catalogue import (
    BUILD_SUBMISSION_APPROVE,
    BUILD_SUBMISSION_CREATE,
    BUILD_SUBMISSION_REJECT,
)
from squid.core.submissions.application.reviews import (
    SubmissionDetail,
    SubmissionReviewRepository,
    SubmissionStatus,
)
from squid.core.submissions.errors import SubmissionNotPendingError
from squid.core.unit_of_work import UnitOfWorkFactory
from squid.core.voting.domain import BuildEditVoteTarget, VoteSessionResult, VoteSessionSnapshot

type Decision = Literal["approve", "reject", "request_changes"]


class ReviewBuilds(BuildRepository, Protocol):
    async def lock_id(self, build_id: int) -> None: ...


class ReviewVotes(Protocol):
    async def lock_id(self, vote_session_id: int) -> None: ...

    async def decide_build_review(self, build_id: int, result: VoteSessionResult) -> None: ...

    async def get(self, vote_session_id: int) -> VoteSessionSnapshot | None: ...

    async def close(self, vote_session_id: int) -> object | None: ...

    async def decide(self, vote_session_id: int, result: VoteSessionResult) -> object | None: ...


class ReviewUnitOfWork(ConversationUnitOfWork, Protocol):
    @property
    def builds(self) -> ReviewBuilds: ...

    @property
    def creators(self) -> CreditDetailRepository: ...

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
        decision: Decision,
        operation_id: UUID,
        *,
        reasons: Sequence[ReasonChoice] = (),
        message: str | None = None,
    ) -> SubmissionDetail:
        """Approve, reject or ask for changes to the candidate revision the reviewer was shown.

        A new build's approval or rejection is an undoable status edit at `revision`. Asking for
        changes keeps it pending, closes its vote and waits on the author, whose next edit opens a
        new review. An edit's decision closes its review vote with that result regardless of the
        tally; approving also writes the change, exactly as voters saw it, in the same
        transaction. Asking for changes to an edit reopens the proposer's draft, and submitting it
        again revises the same edit under a new vote. The decision, its reasons and `message` go
        to the submission's conversation.

        Raises:
            RevisionConflictError: A new build moved past `revision`.
            BuildRevisionMismatchError: An edit's base revision is not `revision`.
            SubmissionNotPendingError: The submission was already decided, or no longer applies.
            ValidationError: The reasons do not suit the decision.
        """
        detail = await self._views.submission(submission_id)
        if detail.as_voter:
            raise NotFoundError
        if detail.submission.kind == "edit":
            await self._decide_edit(detail, revision, decision, reasons, message_body(message))
        elif decision == "request_changes":
            await self.request_changes(detail.submission.build_id, revision, reasons, message)
        else:
            status = BuildStatus.APPROVED if decision == "approve" else BuildStatus.REJECTED
            await self._edits.execute(
                EditCommand(
                    BUILD_STATUS_EDIT,
                    (Revision(EditTarget.build(detail.submission.build_id), revision),),
                    EditValues.of(
                        {
                            "submission_status": status.value,
                            "reasons": [reason.model_dump(mode="json") for reason in reasons],
                            "message": message,
                        }
                    ),
                    operation_id,
                )
            )
        return await self._views.submission(submission_id)

    async def request_changes(
        self, build_id: int, revision: int, reasons: Sequence[ReasonChoice], message: str | None
    ) -> None:
        """Ask the author of new build `build_id` for changes, as `decide` does."""
        message = message_body(message)
        async with self._uow_factory() as uow:
            await self._permissions.require(self._actor, BUILD_SUBMISSION_REJECT, uow=uow)
            build = await uow.builds.get_for_update(build_id)
            if build is None:
                raise NotFoundError
            if build.revision != revision:
                raise RevisionConflictError(Revision(EditTarget.build(build_id), revision), build.revision)
            checked = check_reasons(reasons, ReasonUse.REQUEST_CHANGES, message, category=build.category)
            # The same order as withdrawal and vote closure: build, then vote, then submission.
            await uow.votes.decide_build_review(build_id, VoteSessionResult.CANCELLED)
            if build.submission_status is not BuildStatus.PENDING or not await uow.submission_reviews.request_changes(
                build_id
            ):
                raise SubmissionNotPendingError
            await uow.conversations.append(
                Subject(build_id),
                NewEntry(
                    kind=EntryKind.EVENT,
                    event=EventKind.CHANGES_REQUESTED,
                    author_account_id=self._actor.require_account_id(),
                    from_staff=True,
                    body=message,
                    reasons=checked,
                    revision=revision,
                ),
            )
            await uow.commit()

    async def reject_unanswered(self, *, before: Instant, limit: int = 50) -> int:
        """Reject builds and edits whose requested changes went unanswered since `before`; return how many.

        Squid records the rejection with the `no_response` reason. A case the author revised in
        the meantime is back in review and is skipped.
        """
        worker_name = self._actor.require_worker()
        async with self._uow_factory() as uow:
            subjects = await uow.conversations.unanswered_changes(before=before, limit=limit)
        rejected = 0
        for subject in subjects:
            async with self._uow_factory() as uow:
                if subject.edit_submission_id is not None:
                    revision = await uow.submission_reviews.reject_edit_changes(subject.edit_submission_id)
                    if revision is None:
                        continue
                else:
                    build = await uow.builds.get_for_update(subject.build_id)
                    if (
                        build is None
                        or build.submission_status is not BuildStatus.PENDING
                        or not await uow.conversations.changes_requested(subject)
                    ):
                        continue
                    async with uow.builds.editing(actor=worker_name, source="no_response", operation="moderation"):
                        await uow.builds.reject(build)
                    revision = build.revision
                await uow.conversations.append(
                    subject,
                    NewEntry(
                        kind=EntryKind.EVENT,
                        event=EventKind.REJECTED,
                        from_staff=True,
                        reasons=(ReasonChoice(code="no_response"),),
                        revision=revision,
                    ),
                )
                await uow.commit()
                rejected += 1
        return rejected

    async def withdraw_abandoned(self, *, limit: int = 50) -> int:
        """Withdraw builds whose author deleted the message they were read from; return how many.

        Authors often delete a build-log post to repost it, and the repost is read as its own build.
        Builds somebody has since edited, voted on or discussed stay in review. Nobody is notified,
        as in `withdraw`.
        """
        worker_name = self._actor.require_worker()
        async with self._uow_factory() as uow:
            build_ids = await uow.submission_reviews.abandoned(limit=limit)
        withdrawn = 0
        for build_id in build_ids:
            async with self._uow_factory() as uow:
                build = await uow.builds.get_for_update(build_id)
                if build is None or not await uow.submission_reviews.cancel_abandoned(build_id):
                    continue
                async with uow.builds.editing(actor=worker_name, source="source_deleted", operation="moderation"):
                    await uow.builds.reject(build)
                await uow.commit()
                withdrawn += 1
        return withdrawn

    async def _decide_edit(
        self,
        detail: SubmissionDetail,
        revision: int,
        decision: Decision,
        reasons: Sequence[ReasonChoice],
        message: str | None,
    ) -> None:
        build_id, vote_id = detail.submission.build_id, detail.vote_session_id
        if vote_id is None:
            raise SubmissionNotPendingError
        async with self._uow_factory() as uow:
            node = BUILD_SUBMISSION_APPROVE if decision == "approve" else BUILD_SUBMISSION_REJECT
            await self._permissions.require(self._actor, node, uow=uow)
            # The same order as withdrawal and vote closure: build, then vote, then submission.
            build = await uow.builds.get_for_update(build_id)
            if build is None:
                raise SubmissionNotPendingError
            if decision == "approve":
                if reasons:
                    raise ValidationError
                checked = ()
            else:
                use = ReasonUse.REJECT if decision == "reject" else ReasonUse.REQUEST_CHANGES
                checked = check_reasons(reasons, use, message, category=build.category)
            await uow.votes.lock_id(vote_id)
            vote = await uow.votes.get(vote_id)
            if vote is None or not vote.is_open or not isinstance(vote.target, BuildEditVoteTarget):
                raise SubmissionNotPendingError
            if vote.target.revision != revision:
                raise BuildRevisionMismatchError(build_id, expected=revision, current=vote.target.revision)
            if decision == "reject":
                await uow.votes.decide(vote_id, VoteSessionResult.DENIED)
            elif decision == "request_changes":
                # Marked first, so closing the vote does not cancel the submission.
                if not await uow.submission_reviews.request_edit_changes(detail.submission.id, Instant.now()):
                    raise SubmissionNotPendingError
                await uow.votes.decide(vote_id, VoteSessionResult.CANCELLED)
            else:
                # Closed first, so the worker that applies approved votes finds the build
                # already moved and leaves it alone.
                await uow.votes.decide(vote_id, VoteSessionResult.APPROVED)
                if not await self._builds.write_reviewed_edit(
                    uow, vote.target, author_account_id=vote.author_account_id, vote_id=vote_id
                ):
                    raise SubmissionNotPendingError
            await uow.conversations.append(
                Subject(detail.submission.build_id, detail.submission.id),
                NewEntry(
                    kind=EntryKind.EVENT,
                    event={
                        "approve": EventKind.APPROVED,
                        "reject": EventKind.REJECTED,
                        "request_changes": EventKind.CHANGES_REQUESTED,
                    }[decision],
                    author_account_id=self._actor.require_account_id(),
                    from_staff=True,
                    body=message,
                    reasons=checked,
                    revision=revision,
                ),
            )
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
            previous = await uow.submission_reviews.cancel_pending(submission_id, account_id)
            if vote_id is not None:
                # An edit sent back for changes has no open vote left to close.
                if previous is SubmissionStatus.PENDING and await uow.votes.close(vote_id) is None:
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
