"""Persistence for submission review decisions."""

from collections.abc import Callable
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from whenever import Instant

from squid.core.errors import NotFoundError
from squid.core.persistence.advisory_locks import AdvisoryLockNamespace, lock_uuid
from squid.core.submissions.application.reviews import SubmissionStatus
from squid.core.submissions.domain.drafts import DraftStatus
from squid.core.submissions.errors import SubmissionNotPendingError
from squid.core.submissions.models.entities import SubmissionDraft
from squid.core.submissions.models.reviews import BuildSubmission


class PostgresSubmissionReviews:
    def __init__(self, active_session: Callable[[], AsyncSession]) -> None:
        self._active_session = active_session

    async def target(self, submission_id: UUID, account_id: int) -> tuple[int, int | None] | None:
        result = await self._active_session().execute(
            select(BuildSubmission.build_id, BuildSubmission.edit_vote_id).where(
                BuildSubmission.id == submission_id, BuildSubmission.submitter_account_id == account_id
            )
        )
        row = result.one_or_none()
        return None if row is None else (row.build_id, row.edit_vote_id)

    async def cancel_pending(self, submission_id: UUID, account_id: int) -> SubmissionStatus:
        """Cancel the submission and return the status it had."""
        submission = await self._active_session().scalar(
            select(BuildSubmission).where(BuildSubmission.id == submission_id).with_for_update()
        )
        if submission is None or submission.submitter_account_id != account_id:
            raise NotFoundError
        previous = submission.decision
        if previous not in (SubmissionStatus.PENDING, SubmissionStatus.CHANGES_REQUESTED):
            raise SubmissionNotPendingError
        submission.decision = SubmissionStatus.CANCELLED
        await self._active_session().flush()
        return previous

    async def request_changes(self, build_id: int) -> bool:
        """Mark a new build's submission as waiting on its author; False when it is no longer under review."""
        result = await self._active_session().execute(
            update(BuildSubmission)
            .where(
                BuildSubmission.build_id == build_id,
                BuildSubmission.edit_vote_id.is_(None),
                BuildSubmission.decision.in_((SubmissionStatus.PENDING, SubmissionStatus.CHANGES_REQUESTED)),
            )
            .values(decision=SubmissionStatus.CHANGES_REQUESTED)
            .returning(BuildSubmission.id)
        )
        return result.first() is not None

    async def request_edit_changes(self, submission_id: UUID, now: Instant) -> bool:
        """Mark a pending edit as waiting on its proposer and reopen the draft it came from.

        Returns False when the edit is not pending. A draft that is gone leaves the proposer
        to start a new one, which revises the same edit all the same.
        """
        session = self._active_session()
        changed = await session.scalar(
            update(BuildSubmission)
            .where(
                BuildSubmission.id == submission_id,
                BuildSubmission.edit_vote_id.is_not(None),
                BuildSubmission.decision == SubmissionStatus.PENDING,
            )
            .values(decision=SubmissionStatus.CHANGES_REQUESTED)
            .returning(BuildSubmission.id)
        )
        if changed is None:
            return False
        draft_id = await session.scalar(
            select(SubmissionDraft.id).where(
                SubmissionDraft.status == DraftStatus.SUBMITTED,
                SubmissionDraft.edit_source["result"]["submission_id"].astext == str(submission_id),
            )
        )
        if draft_id is not None:
            await lock_uuid(session, draft_id, namespace=AdvisoryLockNamespace.SUBMISSION_DRAFT_LIFECYCLE)
            draft = await session.scalar(
                select(SubmissionDraft).where(SubmissionDraft.id == draft_id).with_for_update()
            )
            if draft is not None and draft.status is DraftStatus.SUBMITTED and draft.edit_source is not None:
                draft.edit_source = {key: value for key, value in draft.edit_source.items() if key != "result"}
                draft.status = DraftStatus.EDITING
                # It waits for the proposer as long as the request does; the next save sets its expiry.
                draft.expires_at = None
                draft.revision += 1
                draft.updated_at = now
        return True

    async def reject_edit_changes(self, submission_id: UUID) -> int | None:
        """Reject an edit still waiting on its proposer, returning the revision it was based on;
        None when it no longer waits."""
        return await self._active_session().scalar(
            update(BuildSubmission)
            .where(
                BuildSubmission.id == submission_id,
                BuildSubmission.edit_vote_id.is_not(None),
                BuildSubmission.decision == SubmissionStatus.CHANGES_REQUESTED,
            )
            .values(decision=SubmissionStatus.REJECTED)
            .returning(BuildSubmission.base_revision)
        )
