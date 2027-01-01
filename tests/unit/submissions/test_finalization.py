"""Submission finalization tests: the same path serves the bot and the API."""

from collections.abc import Mapping, Sequence
from dataclasses import replace
from functools import partial
from uuid import UUID

import pytest
from whenever import Instant

from squid.core.actors import ActingContext, Actor, UserActor, WorkerActor
from squid.core.builds.domain.credits import Credit, name_credits
from squid.core.builds.domain.version_spec import VersionSpec
from squid.core.builds.form import CURRENT_SUBMISSION_SCHEMA_REVISION, CheckedInFormManifestRegistry, SubmissionOrigin
from squid.core.errors import JSONValue
from squid.core.pagination import Page, PageSelector, offset_page
from squid.core.permissions.application.ports import PermissionRepository
from squid.core.sponsors import PublicSponsor
from squid.core.submissions.application import (
    AppliedDraftChange,
    ClaimedFinalizationJob,
    DraftPreparationSnapshot,
    FinalizationFailureOutcome,
    FinalizationJobSnapshot,
    StoredDraft,
    SubmissionDraftService,
    SubmissionFinalizationService,
    SubmissionFinalizationWorker,
    SubmissionPreparation,
    SubmissionRequestResult,
)
from squid.core.submissions.application.finalization import FinalizationLease
from squid.core.submissions.domain import (
    BuildSubmissionRejected,
    BuildSubmissionResult,
    DraftChange,
    DraftSnapshot,
    DraftStatus,
    FinalizationJobStatus,
    FinalizedBuild,
    NormalizedSubmission,
    SchematicArtifactState,
    SubmissionArtifactReadiness,
    SubmissionAttentionIssue,
    SubmissionAttentionReason,
)
from squid.core.submissions.domain.build_edit import DraftEditResult
from tests.support.draft_uow import DraftScope
from tests.support.unit_of_work import PublishingFakeUnitOfWork

DRAFT_ID = UUID("00000000-0000-4000-8000-000000000401")
JOB_ID = UUID("00000000-0000-4000-8000-000000000402")
CLAIM_TOKEN = UUID("00000000-0000-4000-8000-000000000403")
SCHEMATIC_ID = UUID("00000000-0000-4000-8000-000000000404")
INSTALLATION_ID = UUID("00000000-0000-4000-8000-000000000405")
NOW = Instant.parse_iso("2026-08-11T16:00:00Z")
"""Shared fixture and service clock; _drafts injects it to prevent calendar-dependent expiry."""


class FakeDraftRepository:
    def __init__(self, draft: StoredDraft) -> None:
        self.draft = draft

    async def list_attention(self, *, selector: PageSelector, page_size: int, now: Instant) -> Page[StoredDraft]:
        return offset_page((), offset=selector.offset, page_size=page_size)

    async def change_category(
        self,
        draft_id: UUID,
        category: str,
        answers: Mapping[str, JSONValue],
        *,
        source_issues: tuple[str, ...],
        base_revision: int,
        updated_at: Instant,
        expires_at: Instant | None,
    ) -> StoredDraft:
        raise NotImplementedError

    async def submitter_credit(self, account_id: int) -> Credit | None:
        return None

    async def capacity_used(self, account_id: int, *, now: Instant) -> int:
        return int(self.draft.snapshot.owner_account_id == account_id and not self.draft.inferred)

    async def list_active_for_account(
        self, account_id: int, *, now: Instant, selector: PageSelector, page_size: int
    ) -> Page[StoredDraft]:
        drafts = (self.draft,) if account_id in self.draft.account_ids and not self.draft.expired_at(now) else ()
        return offset_page(drafts, offset=selector.offset, page_size=page_size)

    async def create(self, draft: StoredDraft, *, capacity: int = 10) -> StoredDraft:
        self.draft = draft
        return draft

    async def get(self, draft_id: UUID) -> StoredDraft | None:
        return self.draft if draft_id == self.draft.snapshot.id else None

    async def replayed_change(
        self,
        draft_id: UUID,
        account_id: int,
        change: DraftChange,
        *,
        actor_account_id: int | None = None,
    ) -> AppliedDraftChange | None:
        del draft_id, account_id, change, actor_account_id
        return None

    async def apply_change(
        self,
        draft_id: UUID,
        account_id: int,
        change: DraftChange,
        *,
        updated_at: Instant,
        expires_at: Instant | None,
        actor_account_id: int | None = None,
    ) -> AppliedDraftChange:
        del draft_id, account_id, change, updated_at, expires_at
        raise NotImplementedError

    async def delete_owned(self, draft_id: UUID, account_id: int) -> bool:
        del draft_id, account_id
        return False

    async def add_editor(self, draft_id: UUID, account_id: int, *, limit: int) -> StoredDraft:
        raise NotImplementedError

    async def remove_editor(self, draft_id: UUID, account_id: int) -> StoredDraft:
        raise NotImplementedError

    async def expire_due(self, *, now: Instant, limit: int = 100) -> int:
        del now, limit
        return 0


class FakeArtifacts:
    def __init__(self, readiness: SubmissionArtifactReadiness) -> None:
        self.readiness = readiness
        self.assessed: list[UUID] = []

    async def assess(self, draft_id: UUID) -> SubmissionArtifactReadiness:
        self.assessed.append(draft_id)
        return self.readiness


class FakeSponsors:
    def __init__(self, sponsor: PublicSponsor | None) -> None:
        self.sponsor = sponsor
        self.resolved: list[UUID] = []

    async def resolve(self, installation_id: UUID) -> PublicSponsor | None:
        self.resolved.append(installation_id)
        return self.sponsor


class FakeFinalizationJobs:
    """Record orchestration for one draft, with claims and snapshots supplied by each test.

    This fake does not schedule retries, rotate lease tokens, or persist worker completion.
    """

    def __init__(self) -> None:
        self.snapshot: FinalizationJobSnapshot | None = None
        self.enqueued: NormalizedSubmission | None = None
        self.enqueued_expiry: Instant | None = None
        self.waiting_drafts: tuple[StoredDraft, ...] = ()
        self.attention: tuple[SubmissionAttentionIssue, ...] = ()
        self.claimed: tuple[ClaimedFinalizationJob, ...] = ()
        self.worker_attention: tuple[SubmissionAttentionIssue, ...] = ()
        self.failures: list[str] = []

    async def get(self, draft_id: UUID) -> FinalizationJobSnapshot | None:
        assert draft_id == DRAFT_ID
        return self.snapshot

    async def get_attempt(self, draft_id: UUID, attempt_id: UUID) -> FinalizationJobSnapshot | None:
        snapshot = await self.get(draft_id)
        return snapshot if snapshot is not None and snapshot.job_id == attempt_id else None

    async def list_attempts(
        self, draft_id: UUID, *, selector: PageSelector, page_size: int
    ) -> Page[FinalizationJobSnapshot]:
        snapshot = await self.get(draft_id)
        return offset_page([] if snapshot is None else [snapshot], offset=selector.offset, page_size=page_size)

    async def enqueue(
        self,
        draft: StoredDraft,
        payload: NormalizedSubmission,
        *,
        now: Instant,
        expires_at: Instant | None,
        actor_account_id: int | None = None,
    ) -> FinalizationJobSnapshot:
        assert draft.snapshot.id == DRAFT_ID
        assert (expires_at is None) if draft.ingested else (expires_at is not None and expires_at > now)
        self.enqueued = payload
        self.enqueued_expiry = expires_at
        self.snapshot = _snapshot(FinalizationJobStatus.PENDING)
        return self.snapshot

    async def record_preparation_attention(
        self,
        draft: StoredDraft,
        issues: Sequence[SubmissionAttentionIssue],
        *,
        now: Instant,
        expires_at: Instant | None,
        actor_account_id: int | None = None,
        waiting_for_artifacts: bool = False,
    ) -> DraftPreparationSnapshot:
        assert draft.snapshot.id == DRAFT_ID
        assert (expires_at is None) if draft.ingested else (expires_at is not None and expires_at > now)
        self.attention = tuple(issues)
        return DraftPreparationSnapshot(DRAFT_ID, draft.snapshot.revision, self.attention, waiting_for_artifacts)

    async def reserve_preparations(self, *, now: Instant, limit: int) -> tuple[StoredDraft, ...]:
        result, self.waiting_drafts = self.waiting_drafts[:limit], self.waiting_drafts[limit:]
        return result

    async def claim_next(self, *, now: Instant) -> FinalizationLease | None:
        if not self.claimed:
            return None
        self.active, *rest = self.claimed
        self.claimed = tuple(rest)
        return self.active

    async def load_claim(self, lease: FinalizationLease) -> ClaimedFinalizationJob | None:
        return self.active if lease == self.active else None

    async def needs_attention(
        self,
        job: ClaimedFinalizationJob,
        issues: Sequence[SubmissionAttentionIssue],
        *,
        now: Instant,
        expires_at: Instant,
    ) -> bool:
        assert job == self.active
        assert expires_at > now
        self.worker_attention = tuple(issues)
        return True

    async def fail(
        self,
        job: FinalizationLease,
        error: str,
        *,
        now: Instant,
        retry_at: Instant | None,
        expires_at: Instant,
        max_attempts: int,
    ) -> FinalizationFailureOutcome:
        assert job == self.active
        assert retry_at is None or retry_at > now
        assert expires_at > now
        self.failures.append(error)
        return FinalizationFailureOutcome(applied=True, dead=retry_at is None or job.attempts >= max_attempts)


class FakeWriter:
    def __init__(self, result: BuildSubmissionResult | Exception) -> None:
        self.result = result
        self.payloads: list[NormalizedSubmission] = []

    async def execute(self, job: ClaimedFinalizationJob, *, now: Instant) -> BuildSubmissionResult:
        self.payloads.append(job.payload)
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


def _answers() -> dict[str, JSONValue]:
    return {
        "display_name": "Compact vault",
        "description": "A useful mechanism",
        "capture_width": 3,
        "capture_height": 4,
        "capture_depth": 5,
        "source_version": "26.1.2",
        "version_spec": VersionSpec.from_json({"java": {"include": [{"from": "26.1.2", "to": "26.1.2"}]}}).to_json(),
        "credits": [credit.to_json() for credit in name_credits(["Builder"])],
        "restrictions": ["locational"],
        "restriction_proposals": ["Needs a new restriction"],
        "community_tags": ["compact"],
        "schematic_visibility": "reviewer_only",
    }


def _stored(
    origin: SubmissionOrigin,
    *,
    category: str = "other",
    answers: dict[str, JSONValue] | None = None,
    has_schematic: bool = False,
) -> StoredDraft:
    """Build a draft at NOW; omitted or empty answers use the complete common answer set."""
    return StoredDraft(
        snapshot=DraftSnapshot(
            id=DRAFT_ID,
            owner_account_id=7,
            schema_id="build_submission.v1",
            schema_revision=CURRENT_SUBMISSION_SCHEMA_REVISION,
            category=category,
            answers=answers or _answers(),
        ),
        origin=origin,
        created_at=NOW,
        updated_at=NOW,
        expires_at=NOW.add(days=7, days_assumed_24h_ok=True),
        source_installation_id=INSTALLATION_ID if origin is SubmissionOrigin.PAPER else None,
        has_schematic=has_schematic,
    )


OWNER = UserActor(account_id=7)


def _drafts(repository: FakeDraftRepository, actor: Actor = OWNER) -> SubmissionDraftService:
    """A draft service frozen at `NOW`, so a fixture's expiry never depends on the wall clock."""
    return SubmissionDraftService(
        CheckedInFormManifestRegistry(), now=lambda: NOW, uow_factory=partial(DraftScope, repository), actor=actor
    )


def _snapshot(status: FinalizationJobStatus) -> FinalizationJobSnapshot:
    return FinalizationJobSnapshot(
        job_id=JOB_ID,
        draft_id=DRAFT_ID,
        draft_revision=0,
        status=status,
        attempts=0,
        available_at=NOW,
    )


async def _submit(
    origin: SubmissionOrigin,
    readiness: SubmissionArtifactReadiness,
    *,
    category: str = "other",
    answers: dict[str, JSONValue] | None = None,
    sponsor: PublicSponsor | None = None,
    ingested: bool = False,
) -> tuple[SubmissionRequestResult, FakeFinalizationJobs]:
    draft = _stored(
        origin,
        category=category,
        answers=answers,
        has_schematic=readiness.schematic_state is not SchematicArtifactState.ABSENT,
    )
    if ingested:
        draft = replace(draft, inferred=True, inference_run_id=UUID(int=999))
    repository = FakeDraftRepository(draft)
    drafts = _drafts(repository)
    jobs = FakeFinalizationJobs()
    service = SubmissionFinalizationService(
        drafts,
        SubmissionPreparation(FakeArtifacts(readiness), FakeSponsors(sponsor)),
        uow_factory=partial(FinalizationScope, jobs, repository),
        actor=UserActor(account_id=7),
    )
    outcome = await service.submit(DRAFT_ID, locale="en", now=NOW)
    assert not isinstance(outcome, DraftEditResult)
    return outcome, jobs


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("origin", "category"),
    [
        (SubmissionOrigin.PAPER, "other"),
        (SubmissionOrigin.FABRIC, "other"),
        (SubmissionOrigin.WEB, "flying_machine"),
    ],
)
async def test_minecraft_origins_and_flying_machines_require_a_verified_schematic(
    origin: SubmissionOrigin, category: str
) -> None:
    result, jobs = await _submit(origin, SubmissionArtifactReadiness(), category=category)

    assert result.status == DraftStatus.NEEDS_ATTENTION
    assert jobs.enqueued is None
    assert jobs.attention == (SubmissionAttentionIssue("schematic", SubmissionAttentionReason.SCHEMATIC_REQUIRED),)


@pytest.mark.asyncio
async def test_server_validated_artifact_identity_reaches_target_payload() -> None:
    result, jobs = await _submit(
        SubmissionOrigin.FABRIC,
        SubmissionArtifactReadiness(
            schematic_state=SchematicArtifactState.READY,
            schematic_id=SCHEMATIC_ID,
        ),
    )

    assert result.status is FinalizationJobStatus.PENDING
    assert jobs.enqueued is not None
    assert jobs.enqueued.artifacts.schematic_id == SCHEMATIC_ID


@pytest.mark.asyncio
async def test_public_license_and_rights_are_retained() -> None:
    answers = _answers() | {
        "schematic_visibility": "public_download",
        "schematic_license": "cc_by_nc_4_0",
        "rights_attestation": True,
    }
    _, jobs = await _submit(
        SubmissionOrigin.WEB,
        SubmissionArtifactReadiness(
            schematic_state=SchematicArtifactState.READY,
            schematic_id=SCHEMATIC_ID,
        ),
        answers=answers,
    )

    assert jobs.enqueued is not None
    assert jobs.enqueued.schematic_policy.license is not None
    assert jobs.enqueued.schematic_policy.license.value == "cc_by_nc_4_0"
    assert jobs.enqueued.schematic_policy.rights_attested is True


@pytest.mark.asyncio
async def test_manifest_failures_are_retained_as_stable_attention_codes() -> None:
    answers = _answers()
    del answers["schematic_visibility"]
    ready = SubmissionArtifactReadiness(schematic_state=SchematicArtifactState.READY, schematic_id=SCHEMATIC_ID)
    result, jobs = await _submit(SubmissionOrigin.WEB, ready, answers=answers)

    assert result.status == DraftStatus.NEEDS_ATTENTION
    # Without a schematic there is nothing to share, so nobody is asked how.
    assert (await _submit(SubmissionOrigin.WEB, SubmissionArtifactReadiness(), answers=answers))[1].enqueued is not None
    assert SubmissionAttentionIssue("schematic_visibility", SubmissionAttentionReason.REQUIRED) in jobs.attention


async def _payload() -> NormalizedSubmission:
    repository = FakeDraftRepository(_stored(SubmissionOrigin.WEB))
    drafts = _drafts(repository)
    jobs = FakeFinalizationJobs()
    service = SubmissionFinalizationService(
        drafts,
        SubmissionPreparation(FakeArtifacts(SubmissionArtifactReadiness())),
        uow_factory=partial(FinalizationScope, jobs, repository),
        actor=UserActor(account_id=7),
    )

    await service.submit(DRAFT_ID, locale="en", now=NOW)
    assert jobs.enqueued is not None
    return jobs.enqueued


def _claim(payload: NormalizedSubmission, attempts: int = 1) -> ClaimedFinalizationJob:
    return ClaimedFinalizationJob(
        job_id=JOB_ID,
        draft_id=DRAFT_ID,
        draft_revision=0,
        payload=payload,
        attempts=attempts,
        claimed_at=NOW,
        claim_token=CLAIM_TOKEN,
        requested_by_account_id=7,
    )


@pytest.mark.asyncio
async def test_worker_delegates_successful_completion_to_the_executor() -> None:
    payload = await _payload()
    jobs = FakeFinalizationJobs()
    jobs.claimed = (_claim(payload),)
    target_result = FinalizedBuild(41)
    executor = FakeWriter(target_result)
    attempts: list[ActingContext] = []

    def attempt(context: ActingContext) -> SubmissionFinalizationWorker:
        attempts.append(context)
        return worker

    worker = SubmissionFinalizationWorker(executor, uow_factory=partial(FinalizationScope, jobs), attempts=attempt)

    await worker.process_batch(now=NOW)

    assert executor.payloads == [payload]
    assert attempts[0].effective == WorkerActor(worker_name="submission-finalization")
    assert jobs.failures == []
    assert jobs.worker_attention == ()


@pytest.mark.asyncio
async def test_actionable_target_failure_returns_draft_to_attention() -> None:
    payload = await _payload()
    issue = SubmissionAttentionIssue("restrictions", SubmissionAttentionReason.TARGET_REJECTED)
    jobs = FakeFinalizationJobs()
    jobs.claimed = (_claim(payload),)
    worker = SubmissionFinalizationWorker(
        FakeWriter(BuildSubmissionRejected((issue,))),
        uow_factory=partial(FinalizationScope, jobs),
    )

    await worker.process_batch(now=NOW)

    assert jobs.worker_attention == (issue,)


@pytest.mark.asyncio
async def test_unexpected_failure_retries_then_dead_letters(caplog: pytest.LogCaptureFixture) -> None:
    """Report the exception class without private detail; retry scheduling belongs to the repository."""
    payload = await _payload()
    jobs = FakeFinalizationJobs()
    jobs.claimed = (_claim(payload, attempts=3),)
    worker = SubmissionFinalizationWorker(
        FakeWriter(RuntimeError("secret")), uow_factory=partial(FinalizationScope, jobs)
    )

    await worker.process_batch(now=NOW)

    assert jobs.failures == ["RuntimeError"]
    record = next(record for record in caplog.records if "Submission finalization failed" in record.message)
    assert str(DRAFT_ID) in record.message
    assert str(JOB_ID) in record.message
    assert record.exc_info
    assert isinstance(record.exc_info[1], RuntimeError)


async def test_attachment_wait_resumes_without_extending_retention() -> None:
    draft = _stored(SubmissionOrigin.WEB)
    repository = FakeDraftRepository(draft)
    jobs = FakeFinalizationJobs()
    artifacts = FakeArtifacts(
        SubmissionArtifactReadiness(
            issues=(SubmissionAttentionIssue("media", SubmissionAttentionReason.MEDIA_PROCESSING),),
        )
    )

    def service(*, actor: Actor) -> SubmissionFinalizationService:
        return SubmissionFinalizationService(
            _drafts(repository, actor),
            SubmissionPreparation(artifacts),
            uow_factory=partial(FinalizationScope, jobs, repository),
            actor=actor,
        )

    waiting = await service(actor=UserActor(account_id=7)).submit(DRAFT_ID, locale="en", now=NOW)
    assert isinstance(waiting, DraftPreparationSnapshot)
    assert waiting.waiting_for_artifacts is True
    assert jobs.enqueued is None

    jobs.waiting_drafts = (replace(draft, submission_actor_account_id=7),)
    artifacts.readiness = SubmissionArtifactReadiness()
    await service(actor=WorkerActor(worker_name="test-worker")).resume_waiting(now=NOW.add(seconds=31))
    assert jobs.enqueued is not None
    assert jobs.enqueued_expiry == draft.expires_at


class FinalizationScope(PublishingFakeUnitOfWork[FakeFinalizationJobs]):
    def __init__(self, jobs: FakeFinalizationJobs, drafts: FakeDraftRepository | None = None) -> None:
        super().__init__(jobs)
        self._drafts = drafts

    @property
    def finalization_jobs(self) -> FakeFinalizationJobs:
        return self.state

    @property
    def submission_drafts(self) -> FakeDraftRepository:
        assert self._drafts is not None
        return self._drafts

    @property
    def permissions(self) -> PermissionRepository:
        raise AssertionError("These finalization tests use owner authority.")
