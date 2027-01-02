"""Atomic build, artifact-reference, receipt, and database-event submission writes."""

import logging
from collections.abc import Sequence
from typing import Protocol
from uuid import UUID

from whenever import Instant

from squid.core.actors import Actor, UserActor
from squid.core.builds.application.ports import BuildUnitOfWork
from squid.core.builds.domain.models import SchematicDuplicateInfo
from squid.core.builds.models import Build
from squid.core.errors import InvalidStateError
from squid.core.permissions.errors import PermissionDeniedError
from squid.core.submissions.application.drafts import DraftAccess, DraftUnitOfWork, StoredDraft, SubmissionDraftService
from squid.core.submissions.application.finalization import ClaimedFinalizationJob
from squid.core.submissions.domain import (
    BuildSubmissionRejected,
    DraftStatus,
    FinalizedBuild,
    NormalizedSubmission,
    SubmissionAttentionIssue,
    SubmissionAttentionReason,
)
from squid.core.submissions.errors import DraftAccessDeniedError
from squid.core.unit_of_work import UnitOfWorkFactory

logger = logging.getLogger(__name__)


class SubmissionBuildPreparer(Protocol):
    """Resolve application-owned build facts before acquiring persistence locks."""

    async def prepare(self, submission: NormalizedSubmission) -> Build | BuildSubmissionRejected: ...


class SubmissionDuplicates(Protocol):
    """Find existing builds that resemble a draft's schematics."""

    async def duplicates(self, draft_id: UUID) -> Sequence[SchematicDuplicateInfo]: ...


class BuildSubmissionExecutor:
    """Save a build and its finalization receipt in one transaction.

    The receipt links a finalization attempt to its created build. Saving both
    together lets a retry discover the result without creating another build.

    Prepare the candidate and look for duplicate schematics before locking the
    draft, keeping slow work outside the write transaction. Under the lock,
    recheck permission, claim ownership, draft revision, and attached media
    before saving.
    """

    def __init__(
        self,
        preparation: SubmissionBuildPreparer,
        drafts: SubmissionDraftService | None = None,
        *,
        schematics: SubmissionDuplicates | None = None,
        uow_factory: UnitOfWorkFactory[SubmissionCommitUnitOfWork],
        actor: Actor,
    ) -> None:
        self._actor = actor
        self._uow_factory = uow_factory
        self._preparation = preparation
        self._drafts = drafts
        self._schematics = schematics

    async def execute(
        self, job: ClaimedFinalizationJob, *, now: Instant
    ) -> FinalizedBuild | BuildSubmissionRejected | None:
        """Return the committed build ID, a rejection, or None if the claim was lost.

        Revoked permission produces a rejection. An existing build with the same
        source draft is reused after checking its owner and sponsor details.
        """
        self._actor.require_worker()
        actor_id = job.requested_by_account_id
        if actor_id is None or not await self._authorized(job):
            return BuildSubmissionRejected(
                (SubmissionAttentionIssue("submission", SubmissionAttentionReason.PERMISSION_REVOKED),)
            )
        candidate = await self._preparation.prepare(job.payload)
        if isinstance(candidate, BuildSubmissionRejected):
            return candidate
        if (
            candidate.source_submission_draft_id != job.draft_id
            or candidate.submitter_account_id != job.payload.owner_account_id
            or candidate.sponsor != job.payload.sponsor
        ):
            message = "Prepared build does not match its submission origin."
            raise InvalidStateError(message)
        # A retry can find the build already saved, with its evidence.
        is_new = candidate.id is None  # pyright: ignore[reportUnnecessaryComparison]
        if is_new and self._schematics is not None:
            try:
                if duplicates := await self._schematics.duplicates(job.draft_id):
                    candidate.extra_info["schematic_duplicates"] = list(duplicates)
            except Exception:
                # Reviewers lose a warning; the submitter should not lose the submission.
                logger.exception("Could not check draft %s for duplicate schematics", job.draft_id)
        async with (
            self._uow_factory() as uow,
            uow.builds.editing(
                actor=actor_id,
                operation="create",
                source="submission_finalization",
                correlation_kind="submission_draft",
                correlation_id=str(job.draft_id),
            ),
        ):
            draft = await uow.finalization_jobs.lock_claim(job)
            if draft is None:
                return None
            if not await self._authorized(job, uow):
                return BuildSubmissionRejected(
                    (SubmissionAttentionIssue("submission", SubmissionAttentionReason.PERMISSION_REVOKED),)
                )
            if (
                draft.snapshot.status is not DraftStatus.PROCESSING
                or draft.snapshot.owner_account_id != job.payload.owner_account_id
                or draft.snapshot.revision != job.draft_revision
            ):
                message = "Submission claim no longer matches its source draft."
                raise InvalidStateError(message)
            candidate = candidate.copy_for_edit(source_messages=draft.source_messages)
            candidate.predecessor_id = draft.predecessor_id
            candidate.iteration_note = draft.iteration_note
            candidate.ai_generated = draft.ingested
            await uow.finalization_jobs.require_current_media(
                job.draft_id, job.payload.artifacts.normalized_media_upload_ids
            )
            existing = await uow.builds.get_by_source_submission_draft_id(job.draft_id)
            if existing is not None:
                if (
                    existing.submitter_account_id != job.payload.owner_account_id
                    or existing.sponsor != candidate.sponsor
                ):
                    message = "Existing source build has conflicting immutable origin."
                    raise InvalidStateError(message)
                candidate = existing
            else:
                credits = candidate.credits
                await uow.builds.save(candidate)
                await uow.creators.file_credit_details(candidate.id, credits, account_id=actor_id)
            assert candidate.id is not None
            await uow.finalization_jobs.attach_schematics(job, candidate.id, now=now)
            result = FinalizedBuild(candidate.id)
            if not await uow.finalization_jobs.complete(job, result, now=now):
                message = "Submission authority changed inside its locked transaction."
                raise InvalidStateError(message)
            await uow.commit()
        return result

    async def _authorized(self, job: ClaimedFinalizationJob, uow: DraftUnitOfWork | None = None) -> bool:
        if job.requested_by_account_id is None:
            return False
        requester = UserActor(account_id=job.requested_by_account_id)
        if self._drafts is None:
            return job.requested_by_account_id == job.payload.owner_account_id
        try:
            if uow is None:
                async with self._uow_factory() as check:
                    await self._drafts.get_accessible_in(
                        check, job.draft_id, requester, access=DraftAccess.OWNER_OR_STAFF
                    )
            else:
                await self._drafts.get_accessible_in(uow, job.draft_id, requester, access=DraftAccess.OWNER_OR_STAFF)
        except DraftAccessDeniedError, PermissionDeniedError:
            return False
        return True


class SubmissionCommitRepository(Protocol):
    async def attach_schematics(self, job: ClaimedFinalizationJob, build_id: int, *, now: Instant) -> None: ...

    async def lock_claim(self, job: ClaimedFinalizationJob) -> StoredDraft | None: ...
    async def require_current_media(self, draft_id: UUID, upload_ids: tuple[UUID, ...]) -> None: ...
    async def complete(self, job: ClaimedFinalizationJob, result: FinalizedBuild, *, now: Instant) -> bool: ...


class SubmissionCommitUnitOfWork(BuildUnitOfWork, DraftUnitOfWork, Protocol):
    @property
    def finalization_jobs(self) -> SubmissionCommitRepository: ...
