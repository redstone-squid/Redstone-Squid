"""Turn completed submission drafts into queued build creation work.

SubmissionFinalizationService validates the draft's form answers and checks its
attachments before storing a finalization attempt. SubmissionFinalizationWorker
claims that attempt and delegates build creation to a SubmissionExecutor. The
stored attempt survives restarts, so clients can retrieve its progress or result.
"""

import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Protocol
from uuid import UUID

from whenever import Instant

from squid.core.actors import ActingContext, Actor, AnonymousActor, UserActor
from squid.core.builds.form import SubmissionOrigin
from squid.core.builds.models import Build
from squid.core.errors import DataIntegrityError, InvalidStateError, ValidationError
from squid.core.i18n import tr
from squid.core.pagination import FIRST_PAGE, Page, PageSelector
from squid.core.permissions.errors import PermissionDeniedError
from squid.core.submissions.application.drafts import (
    DEFAULT_DRAFT_RETENTION_DAYS,
    DraftAccess,
    DraftUnitOfWork,
    StoredDraft,
    SubmissionDraftService,
    draft_actor_id,
)
from squid.core.submissions.application.preparation import (
    PreparationRejected,
    PreparationWaiting,
    SubmissionPreparation,
)
from squid.core.submissions.domain import DraftRevisionConflictError, DraftStatus
from squid.core.submissions.domain.build_edit import DraftEditResult, EditFileSelection
from squid.core.submissions.domain.finalization import (
    BuildSubmissionRejected,
    BuildSubmissionResult,
    FinalizationJobStatus,
    FinalizedBuild,
    NormalizedSubmission,
    SubmissionAttentionIssue,
    SubmissionAttentionReason,
)
from squid.core.submissions.errors import (
    DraftAccessDeniedError,
    DraftNotFoundError,
    DraftStateConflictError,
    DraftValidationError,
)
from squid.core.unit_of_work import UnitOfWorkFactory
from squid.core.validation import RuleIssue
from squid.core.worker_context import worker_execution
from squid_i18n import md_tr

MAX_FINALIZATION_JOB_CLAIM = 32
DEFAULT_FINALIZATION_ATTEMPTS = 3
logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class FinalizationLease:
    """Identity and ownership of an attempt, independent of its stored input."""

    job_id: UUID
    draft_id: UUID
    draft_revision: int
    attempts: int
    claimed_at: Instant
    claim_token: UUID
    requested_by_account_id: int | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class ClaimedFinalizationJob(FinalizationLease):
    """A leased attempt with verified input ready for the executor."""

    payload: NormalizedSubmission

    def __post_init__(self) -> None:
        if self.job_id.int == 0 or self.claim_token.int == 0 or self.attempts < 1:
            msg = tr(
                t"submissions-claimed-finalization-metadata-invalid "
                t"= claimed submission finalization metadata is invalid"
            )
            raise DataIntegrityError(msg)


@dataclass(frozen=True, slots=True)
class FinalizationJobSnapshot:
    """Progress and outcome of one submission attempt.

    attempt_number identifies successive submissions of the same draft, such as
    resubmitting after correcting an issue. attempts counts worker claims of
    this particular attempt, including retries after failures.
    """

    job_id: UUID
    draft_id: UUID
    draft_revision: int
    status: FinalizationJobStatus
    attempts: int
    available_at: Instant
    claimed_at: Instant | None = None
    claim_token: UUID | None = None
    completed_at: Instant | None = None
    attention_at: Instant | None = None
    dead_at: Instant | None = None
    last_error: str | None = None
    issues: tuple[SubmissionAttentionIssue, ...] = ()
    result: FinalizedBuild | None = None
    attempt_number: int = 1
    submission_id: UUID | None = None
    input_sha256: str | None = None


@dataclass(frozen=True, slots=True)
class FinalizationFailureOutcome:
    """Result of an unexpected failure transition guarded by a claim token."""

    applied: bool
    dead: bool


@dataclass(frozen=True, slots=True)
class DraftPreparationSnapshot:
    """Draft issues recorded before an executable attempt exists."""

    draft_id: UUID
    draft_revision: int
    issues: tuple[SubmissionAttentionIssue, ...]
    waiting_for_artifacts: bool = False

    @property
    def status(self) -> DraftStatus:
        return DraftStatus.NEEDS_ATTENTION


type SubmissionRequestResult = FinalizationJobSnapshot | DraftPreparationSnapshot


class SubmissionExecutor(Protocol):
    """Create a build for a claimed finalization attempt.

    Success means the build, its attachment references, and the result linking
    the attempt to that build have committed together. Return None if another
    worker has replaced the claim, or a rejection if the draft needs correction.
    """

    async def execute(self, job: ClaimedFinalizationJob, *, now: Instant) -> BuildSubmissionResult | None: ...


class FinalizationJobRepository(Protocol):
    """Store finalization attempts and update their source drafts together.

    Each attempt retains the prepared submission for workers to retry. Claims
    carry a token so a replaced worker cannot update the attempt's outcome.
    The caller commits these operations before executing claimed work.
    """

    async def get(self, draft_id: UUID) -> FinalizationJobSnapshot | None: ...

    async def get_attempt(self, draft_id: UUID, attempt_id: UUID) -> FinalizationJobSnapshot | None: ...

    async def list_attempts(
        self, draft_id: UUID, *, selector: PageSelector, page_size: int
    ) -> Page[FinalizationJobSnapshot]: ...

    async def enqueue(
        self,
        draft: StoredDraft,
        payload: NormalizedSubmission,
        *,
        now: Instant,
        expires_at: Instant | None,
        actor_account_id: int,
    ) -> FinalizationJobSnapshot: ...

    async def record_preparation_attention(
        self,
        draft: StoredDraft,
        issues: Sequence[SubmissionAttentionIssue],
        *,
        now: Instant,
        expires_at: Instant | None,
        waiting_for_artifacts: bool = False,
        actor_account_id: int | None,
    ) -> SubmissionRequestResult: ...

    async def reserve_preparations(self, *, now: Instant, limit: int) -> tuple[StoredDraft, ...]: ...

    async def claim_next(self, *, now: Instant) -> FinalizationLease | None: ...

    async def load_claim(self, lease: FinalizationLease) -> ClaimedFinalizationJob | None: ...

    async def needs_attention(
        self,
        job: ClaimedFinalizationJob,
        issues: Sequence[SubmissionAttentionIssue],
        *,
        now: Instant,
        expires_at: Instant,
    ) -> bool: ...

    async def fail(
        self,
        job: FinalizationLease,
        error: str,
        *,
        now: Instant,
        retry_at: Instant | None,
        expires_at: Instant,
        max_attempts: int,
    ) -> FinalizationFailureOutcome: ...


class DraftEditor(Protocol):
    async def lineage_confirmed(self, build_id: int, revision: int) -> bool: ...
    async def confirm_lineage(self, build_id: int, revision: int) -> None: ...
    async def open(
        self, build_id: int, capabilities: frozenset[str], locale: str | None
    ) -> tuple[StoredDraft, bool]: ...
    async def preview(self, draft_id: UUID, locale: str | None) -> Build: ...
    async def change_category(self, draft_id: UUID, category: str, *, base_revision: int) -> StoredDraft: ...
    async def create(
        self,
        build_id: int,
        category: str,
        capabilities: frozenset[str],
        locale: str | None,
        *,
        iteration_note: str | None = None,
        split_revision: int | None = None,
        draft_id: UUID | None = None,
        origin: SubmissionOrigin = SubmissionOrigin.WEB,
    ) -> StoredDraft: ...
    async def finish(
        self,
        draft_id: UUID,
        locale: str | None,
        *,
        expected_revision: int | None = None,
        comment: str | None = None,
        files: EditFileSelection | None = None,
    ) -> DraftEditResult: ...
    async def rebase(self, draft_id: UUID, expected_revision: int) -> StoredDraft: ...


class SubmissionFinalizationService:
    """Check a submission draft and queue it for build creation.

    Form validation checks the answers; preparation resolves sponsor details
    and attachment readiness. Problems keep the draft editable for correction.
    If only attachment processing remains, the worker rechecks preparation
    automatically. A ready submission becomes a stored finalization attempt.
    """

    def __init__(
        self,
        drafts: SubmissionDraftService,
        preparation: SubmissionPreparation,
        *,
        uow_factory: UnitOfWorkFactory[FinalizationUnitOfWork],
        editor: DraftEditor | None = None,
        retention_days: int = DEFAULT_DRAFT_RETENTION_DAYS,
        attempts: Callable[[ActingContext], SubmissionFinalizationService] | None = None,
        actor: Actor,
    ) -> None:
        self._actor = actor
        self._attempts = attempts or (lambda _attempt: self)
        if retention_days < 1:
            msg = tr(t"submissions-attention-retention-positive = finalization attention retention must be positive")
            raise InvalidStateError(msg)
        self.editor = editor
        self._drafts = drafts
        self._preparation = preparation
        self._uow_factory = uow_factory
        self._retention_days = retention_days

    async def submit(
        self,
        draft_id: UUID,
        *,
        locale: str | None,
        now: Instant | None = None,
        expected_revision: int | None = None,
        comment: str | None = None,
        files: EditFileSelection | None = None,
    ) -> SubmissionRequestResult | DraftEditResult:
        """Queue a validated draft or retain the issues that prevent finalization.

        Repeated requests return the active job or completed result. If only
        artifact processing remains, retain a wait that the worker can recheck.
        Other preparation issues are retained for correction before resubmission.
        """
        actor = self._actor
        current = await self._drafts.get_accessible(draft_id, access=DraftAccess.OWNER_OR_STAFF)
        if current.edit_source is not None:
            if self.editor is None:
                raise InvalidStateError
            return await self.editor.finish(
                draft_id, locale, expected_revision=expected_revision, comment=comment, files=files
            )
        if (
            expected_revision is not None
            and current.snapshot.status not in {DraftStatus.PROCESSING, DraftStatus.SUBMITTED}
            and current.snapshot.revision != expected_revision
        ):
            raise DraftRevisionConflictError(expected=expected_revision, current=current.snapshot.revision)
        if files is not None:
            msg = "File edits require a draft of a published build."
            raise ValidationError(msg)
        return await self._submit(current, actor, locale=locale, now=now or Instant.now(), refresh_retention=True)

    async def _submit(
        self, current: StoredDraft, actor: Actor, *, locale: str | None, now: Instant, refresh_retention: bool
    ) -> SubmissionRequestResult:
        draft_id = current.snapshot.id
        if current.snapshot.status is DraftStatus.PROCESSING:
            async with self._uow_factory() as uow:
                existing = await uow.finalization_jobs.get(draft_id)
            if existing is not None and existing.status in {
                FinalizationJobStatus.PENDING,
                FinalizationJobStatus.CLAIMED,
            }:
                return existing
            msg = tr(t"submissions-finalization-job-missing = processing draft has no active finalization job")
            raise InvalidStateError(msg)
        if current.snapshot.status is DraftStatus.SUBMITTED:
            async with self._uow_factory() as uow:
                existing = await uow.finalization_jobs.get(draft_id)
            if existing is None or existing.status is not FinalizationJobStatus.COMPLETED:
                msg = tr(
                    t"submissions-finalization-result-missing = submitted draft has no retained finalization result"
                )
                raise InvalidStateError(msg)
            return existing

        touched_at = now
        expires_at = current.expiry_after(touched_at, self._retention_days) if refresh_retention else current.expires_at
        try:
            async with self._uow_factory() as uow:
                latest = await self._drafts.get_accessible_in(uow, draft_id, actor, access=DraftAccess.OWNER_OR_STAFF)
            validated = await self._drafts.validate_snapshot(latest, locale=locale)
            if validated.draft.snapshot.revision != current.snapshot.revision:
                raise DraftRevisionConflictError(
                    expected=current.snapshot.revision, current=validated.draft.snapshot.revision
                )
        except DraftValidationError as error:
            issues = _manifest_issues(error)
            async with self._uow_factory() as uow:
                await self._drafts.get_accessible_in(uow, draft_id, actor, access=DraftAccess.OWNER_OR_STAFF)
                result = await uow.finalization_jobs.record_preparation_attention(
                    current,
                    issues,
                    now=touched_at,
                    expires_at=expires_at,
                    actor_account_id=draft_actor_id(actor),
                )
                await uow.commit()
                return result

        preparation = await self._preparation.prepare(validated)
        if isinstance(preparation, PreparationRejected | PreparationWaiting):
            async with self._uow_factory() as uow:
                await self._drafts.get_accessible_in(uow, draft_id, actor, access=DraftAccess.OWNER_OR_STAFF)
                result = await uow.finalization_jobs.record_preparation_attention(
                    validated.draft,
                    preparation.issues,
                    now=touched_at,
                    expires_at=expires_at,
                    waiting_for_artifacts=isinstance(preparation, PreparationWaiting),
                    actor_account_id=draft_actor_id(actor),
                )
                await uow.commit()
                return result
        async with self._uow_factory() as uow:
            await self._drafts.get_accessible_in(uow, draft_id, actor, access=DraftAccess.OWNER_OR_STAFF)
            result = await uow.finalization_jobs.enqueue(
                validated.draft,
                preparation.value,
                now=touched_at,
                expires_at=expires_at,
                actor_account_id=draft_actor_id(actor),
            )
            await uow.commit()
            return result

    async def resume_waiting(self, *, now: Instant, limit: int = 8) -> None:
        """Recheck reserved attachment waits without renewing their retention period.

        Each recheck is its own invocation, run by the service `attempts` opens. A failed
        recheck is logged and becomes due again without holding up the other drafts.
        """
        self._actor.require_worker()
        async with self._uow_factory() as uow:
            drafts = await uow.finalization_jobs.reserve_preparations(now=now, limit=limit)
            await uow.commit()
        for draft in drafts:
            with worker_execution("submission-preparation", draft.preparation_attempt) as attempt:
                try:
                    await self._attempts(attempt)._resume(draft, now=now)
                except DraftRevisionConflictError, DraftNotFoundError, DraftStateConflictError:
                    # Edits, deletion, expiry, or account merges invalidate this reservation.
                    continue
                except Exception:
                    logger.exception("Could not recheck attachments for draft %s; will retry", draft.snapshot.id)

    async def _resume(self, draft: StoredDraft, *, now: Instant) -> None:
        """Submit a reserved draft as its requester, or record that they lost permission."""
        requester = (
            UserActor(account_id=draft.submission_actor_account_id)
            if draft.submission_actor_account_id is not None
            else AnonymousActor()
        )
        try:
            await self._submit(draft, requester, locale=None, now=now, refresh_retention=False)
        except DraftAccessDeniedError, PermissionDeniedError:
            async with self._uow_factory() as uow:
                await uow.finalization_jobs.record_preparation_attention(
                    draft,
                    (SubmissionAttentionIssue("submission", SubmissionAttentionReason.PERMISSION_REVOKED),),
                    now=now,
                    expires_at=draft.expires_at,
                    actor_account_id=draft.submission_actor_account_id,
                )
                await uow.commit()

    async def status(self, draft_id: UUID) -> SubmissionRequestResult | DraftEditResult | None:
        """Return retained finalization state after checking owner or staff access."""
        actor = self._actor
        async with self._uow_factory() as uow:
            draft = await self._drafts.get_accessible_in(uow, draft_id, actor)
            if draft.edit_source is not None:
                return draft.edit_source.result
            if draft.preparation_issues:
                return DraftPreparationSnapshot(
                    draft_id,
                    draft.snapshot.revision,
                    draft.preparation_issues,
                    draft.preparation_retry_at is not None,
                )
            return await uow.finalization_jobs.get(draft_id)

    async def attempt(self, draft_id: UUID, attempt_id: UUID) -> FinalizationJobSnapshot | None:
        """Read a retained attempt only within its accessible parent draft."""
        actor = self._actor
        async with self._uow_factory() as uow:
            await self._drafts.get_accessible_in(uow, draft_id, actor)
            return await uow.finalization_jobs.get_attempt(draft_id, attempt_id)

    async def attempts(
        self, draft_id: UUID, *, selector: PageSelector = FIRST_PAGE, page_size: int = 20
    ) -> Page[FinalizationJobSnapshot]:
        """Page attempt history newest first."""
        actor = self._actor
        async with self._uow_factory() as uow:
            await self._drafts.get_accessible_in(uow, draft_id, actor)
            return await uow.finalization_jobs.list_attempts(draft_id, selector=selector, page_size=page_size)


class SubmissionFinalizationWorker:
    """Run bounded finalization batches with retry and dead-letter handling."""

    def __init__(
        self,
        executor: SubmissionExecutor,
        *,
        uow_factory: UnitOfWorkFactory[FinalizationUnitOfWork],
        max_attempts: int = DEFAULT_FINALIZATION_ATTEMPTS,
        retention_days: int = DEFAULT_DRAFT_RETENTION_DAYS,
        preparation: SubmissionFinalizationService | None = None,
        attempts: Callable[[ActingContext], SubmissionFinalizationWorker] | None = None,
    ) -> None:
        if max_attempts < 1 or retention_days < 1:
            msg = tr(t"submissions-retry-retention-limits = finalization retry and retention limits must be positive")
            raise InvalidStateError(msg)
        self._uow_factory = uow_factory
        self._executor = executor
        self._max_attempts = max_attempts
        self._retention_days = retention_days
        self._preparation = preparation
        self._attempts = attempts or (lambda _attempt: self)

    async def process_batch(self, *, limit: int = 8, now: Instant | None = None) -> None:
        """Recheck attachment waits, then claim and process up to limit jobs in order.

        Commit claims before running the executor. Unexpected exceptions are
        recorded for retry; cancellations leave the lease to expire. Successful
        execution has already committed its build and receipt. Each job is its own
        invocation, run by the worker `attempts` opens.
        """
        if not 1 <= limit <= MAX_FINALIZATION_JOB_CLAIM:
            maximum = MAX_FINALIZATION_JOB_CLAIM
            raise InvalidStateError(
                md_tr(
                    t"submissions-claim-limit = finalization claim limit must be between 1 and {maximum}",
                )
            )
        if self._preparation is not None:
            await self._preparation.resume_waiting(now=now or Instant.now(), limit=limit)
        for _ in range(limit):
            async with self._uow_factory() as uow:
                lease = await uow.finalization_jobs.claim_next(now=now or Instant.now())
                if lease is None:
                    return
                await uow.commit()
            with worker_execution("submission-finalization", lease.claim_token) as attempt:
                await self._attempts(attempt)._process(lease, now=now)

    async def _process(self, lease: FinalizationLease, *, now: Instant | None) -> None:
        if lease.attempts > self._max_attempts:
            # A recorded failure stops at the limit, so the last worker died holding its claim.
            logger.error("Submission finalization abandoned for draft %s, job %s", lease.draft_id, lease.job_id)
            await self._fail(lease, "Abandoned", now=now, retryable=True)
            return
        retryable = True
        try:
            async with self._uow_factory() as uow:
                try:
                    job = await uow.finalization_jobs.load_claim(lease)
                except DataIntegrityError:
                    # Retrying the same retained bytes cannot repair them.
                    retryable = False
                    raise
            if job is None:
                return
            result = await self._executor.execute(job, now=lease.claimed_at)
        except Exception as error:
            logger.exception("Submission finalization failed for draft %s, job %s", lease.draft_id, lease.job_id)
            await self._fail(lease, type(error).__name__, now=now, retryable=retryable)
            return

        if isinstance(result, BuildSubmissionRejected):
            rejected_at = now or Instant.now()
            async with self._uow_factory() as uow:
                await uow.finalization_jobs.needs_attention(
                    job,
                    result.issues,
                    now=rejected_at,
                    expires_at=rejected_at.add(days=self._retention_days, days_assumed_24h_ok=True),
                )
                await uow.commit()
            return

    async def _fail(self, lease: FinalizationLease, error: str, *, now: Instant | None, retryable: bool) -> None:
        """Schedule a retry, or give up at the attempt limit or when retrying cannot help."""
        failed_at = now or Instant.now()
        async with self._uow_factory() as uow:
            await uow.finalization_jobs.fail(
                lease,
                error,
                now=failed_at,
                retry_at=failed_at.add(seconds=_retry_delay(lease.attempts)) if retryable else None,
                expires_at=failed_at.add(days=self._retention_days, days_assumed_24h_ok=True),
                max_attempts=self._max_attempts,
            )
            await uow.commit()


def _manifest_issues(error: DraftValidationError) -> tuple[SubmissionAttentionIssue, ...]:
    issues: list[SubmissionAttentionIssue] = []
    for issue in error.field_issues:
        try:
            attention = SubmissionAttentionIssue(
                issue.field,
                SubmissionAttentionReason(issue.params.reason if isinstance(issue, RuleIssue) else issue.code.value),
            )
        except ValueError:
            attention = SubmissionAttentionIssue("submission", SubmissionAttentionReason.TARGET_REJECTED)
        if attention not in issues:
            issues.append(attention)
    return tuple(issues) or (SubmissionAttentionIssue("submission", SubmissionAttentionReason.TARGET_REJECTED),)


def _retry_delay(attempts: int) -> int:
    return min(300, 2 ** min(attempts, 8))


class FinalizationUnitOfWork(DraftUnitOfWork, Protocol):
    @property
    def finalization_jobs(self) -> FinalizationJobRepository: ...
