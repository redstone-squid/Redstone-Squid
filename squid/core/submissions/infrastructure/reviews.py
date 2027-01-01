"""Persistence for submission review decisions."""

from collections.abc import Callable
from uuid import UUID

from sqlalchemy import ColumnElement, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from whenever import Instant

from squid.core.builds.domain import BuildStatus
from squid.core.builds.models import Build, BuildSourceMessage
from squid.core.conversations.models import Conversation
from squid.core.errors import NotFoundError
from squid.core.messages.models import Message
from squid.core.persistence.advisory_locks import AdvisoryLockNamespace, lock_uuid
from squid.core.submissions.application.reviews import SubmissionStatus
from squid.core.submissions.domain.drafts import DraftStatus
from squid.core.submissions.errors import SubmissionNotPendingError
from squid.core.submissions.models.entities import SubmissionDraft, SubmissionDraftChange
from squid.core.submissions.models.reviews import BuildSubmission
from squid.core.voting.models import BuildVoteSession, Vote

SOURCE_DELETED: ColumnElement[bool] = (
    BuildSubmission.edit_vote_id.is_(None)
    & select(BuildSourceMessage.build_id).where(BuildSourceMessage.build_id == BuildSubmission.build_id).exists()
    & ~select(BuildSourceMessage.build_id)
    .join(Message, Message.id == BuildSourceMessage.message_id)
    .where(BuildSourceMessage.build_id == BuildSubmission.build_id, Message.deleted_at.is_(None))
    .exists()
)
"""A new build came from Discord messages and every one of them is deleted."""

# Inference writes a draft's first revision, and saving the build writes its first. Later ones are someone's edits.
_ABANDONED = (
    SOURCE_DELETED
    & (BuildSubmission.decision == SubmissionStatus.PENDING)
    & select(Build.id)
    .join(SubmissionDraft, SubmissionDraft.id == Build.source_submission_draft_id)
    .where(
        Build.id == BuildSubmission.build_id,
        Build.submission_status == BuildStatus.PENDING,
        Build.revision == 1,
        SubmissionDraft.inferred,
        ~select(SubmissionDraftChange.id)
        .where(SubmissionDraftChange.draft_id == SubmissionDraft.id, SubmissionDraftChange.resulting_revision > 1)
        .exists(),
    )
    .exists()
    & ~select(Conversation.id).where(Conversation.build_id == BuildSubmission.build_id).exists()
    & ~select(Vote.id)
    .join(BuildVoteSession, BuildVoteSession.vote_session_id == Vote.vote_session_id)
    .where(BuildVoteSession.build_id == BuildSubmission.build_id)
    .exists()
)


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

    async def abandoned(self, *, limit: int) -> tuple[int, ...]:
        """Builds read from messages that are now deleted, which nobody has edited, voted on or discussed."""
        rows = await self._active_session().scalars(
            select(BuildSubmission.build_id).where(_ABANDONED).order_by(BuildSubmission.build_id).limit(limit)
        )
        return tuple(rows)

    async def cancel_abandoned(self, build_id: int) -> bool:
        """Cancel the build's submission; False when it is no longer abandoned."""
        cancelled = await self._active_session().scalar(
            update(BuildSubmission)
            .where(BuildSubmission.build_id == build_id, _ABANDONED)
            .values(decision=SubmissionStatus.CANCELLED)
            .returning(BuildSubmission.id)
        )
        return cancelled is not None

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
