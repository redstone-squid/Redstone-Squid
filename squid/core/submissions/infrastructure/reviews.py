"""Persistence for submission review decisions."""

from collections.abc import Callable
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from squid.core.errors import NotFoundError
from squid.core.submissions.application.reviews import SubmissionStatus
from squid.core.submissions.errors import SubmissionNotPendingError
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

    async def cancel_pending(self, submission_id: UUID, account_id: int) -> None:
        submission = await self._active_session().scalar(
            select(BuildSubmission).where(BuildSubmission.id == submission_id).with_for_update()
        )
        if submission is None or submission.submitter_account_id != account_id:
            raise NotFoundError
        if submission.decision != SubmissionStatus.PENDING:
            raise SubmissionNotPendingError
        submission.decision = SubmissionStatus.CANCELLED
        await self._active_session().flush()

    async def set_feedback(self, build_id: int, feedback: str | None, *, edit_vote_id: int | None = None) -> None:
        edit = (
            BuildSubmission.edit_vote_id.is_(None)
            if edit_vote_id is None
            else BuildSubmission.edit_vote_id == edit_vote_id
        )
        await self._active_session().execute(
            update(BuildSubmission).where(BuildSubmission.build_id == build_id, edit).values(feedback=feedback)
        )
