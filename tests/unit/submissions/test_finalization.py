"""Submission finalization tests: the same path serves the bot and the API."""

from collections.abc import Mapping, Sequence
from dataclasses import replace
from functools import partial
from uuid import UUID

import pytest
from whenever import Instant

from squid.core.actors import ActingContext, UserActor, WorkerActor
from squid.core.builds.form import CheckedInFormManifestRegistry, SubmissionOrigin
from squid.core.errors import DataIntegrityError, JSONValue
from squid.core.pagination import Page, PageSelector, offset_page
from squid.core.permissions.application.ports import PermissionRepository
from squid.core.sponsors import PublicSponsor
from squid.core.submissions.application import (
    AppliedDraftChange,
    AppliedDraftUpgrade,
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
from squid.core.submissions.domain import (
    BuildSubmissionRejected,
    BuildSubmissionResult,
    DoorSubmissionDetails,
    DraftChange,
    DraftSnapshot,
    DraftStatus,
    ExtenderSubmissionDetails,
    FinalizationJobStatus,
    FinalizedBuild,
    GeneralSubmissionDetails,
    NormalizedSubmission,
    SchematicArtifactState,
    SubmissionArtifactReadiness,
    SubmissionAttentionIssue,
    SubmissionAttentionReason,
    SubmissionCategory,
)
from squid.core.submissions.domain.build_edit import DraftEditResult
from squid.core.submissions.errors import DraftAccessDeniedError
from squid.core.submissions.infrastructure.finalization_payloads import (
    LEGACY_TAGS_FIELD,
    decode_submission,
    encode_submission,
)
from tests.support.draft_uow import DraftScope
from tests.support.expansion import expansion_document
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

    async def list_active_for_account(
        self,
        account_id: int,
        *,
        now: Instant,
        limit: int,
    ) -> tuple[StoredDraft, ...]:
        del now, limit
        return (self.draft,) if self.draft.snapshot.owner_account_id == account_id else ()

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
        expires_at: Instant,
        actor_account_id: int | None = None,
    ) -> AppliedDraftChange:
        del draft_id, account_id, change, updated_at, expires_at
        raise NotImplementedError

    async def upgrade_manifest(
        self,
        draft_id: UUID,
        account_id: int,
        *,
        expected_revision: int,
        target_schema_revision: int,
        answers: Mapping[str, JSONValue],
        updated_at: Instant,
        expires_at: Instant,
    ) -> AppliedDraftUpgrade:
        del draft_id, account_id, expected_revision, target_schema_revision, answers, updated_at, expires_at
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

    async def assess(self, draft_id: UUID, *, context: ActingContext) -> SubmissionArtifactReadiness:
        self.assessed.append(draft_id)
        return self.readiness


class FakeSponsors:
    def __init__(self, sponsor: PublicSponsor | None) -> None:
        self.sponsor = sponsor
        self.resolved: list[UUID] = []

    async def resolve(self, installation_id: UUID, *, context: ActingContext) -> PublicSponsor | None:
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
        expires_at: Instant,
        actor_account_id: int | None = None,
    ) -> FinalizationJobSnapshot:
        assert draft.snapshot.id == DRAFT_ID
        assert expires_at > now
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
        expires_at: Instant,
        actor_account_id: int | None = None,
        waiting_for_artifacts: bool = False,
    ) -> DraftPreparationSnapshot:
        assert draft.snapshot.id == DRAFT_ID
        assert expires_at > now
        self.attention = tuple(issues)
        return DraftPreparationSnapshot(DRAFT_ID, draft.snapshot.revision, self.attention, waiting_for_artifacts)

    async def reserve_preparations(self, *, now: Instant, limit: int) -> tuple[StoredDraft, ...]:
        result, self.waiting_drafts = self.waiting_drafts[:limit], self.waiting_drafts[limit:]
        return result

    async def claim(self, *, now: Instant, limit: int) -> tuple[ClaimedFinalizationJob, ...]:
        assert limit >= 1
        del now
        return self.claimed

    async def needs_attention(
        self,
        job: ClaimedFinalizationJob,
        issues: Sequence[SubmissionAttentionIssue],
        *,
        now: Instant,
        expires_at: Instant,
    ) -> bool:
        assert job in self.claimed
        assert expires_at > now
        self.worker_attention = tuple(issues)
        return True

    async def fail(
        self,
        job: ClaimedFinalizationJob,
        error: str,
        *,
        now: Instant,
        retry_at: Instant,
        expires_at: Instant,
        max_attempts: int,
    ) -> FinalizationFailureOutcome:
        assert job in self.claimed
        assert retry_at > now
        assert expires_at > now
        self.failures.append(error)
        return FinalizationFailureOutcome(applied=True, dead=job.attempts >= max_attempts)


class FakeWriter:
    def __init__(self, result: BuildSubmissionResult | Exception) -> None:
        self.result = result
        self.payloads: list[NormalizedSubmission] = []
        self.contexts: list[ActingContext] = []

    async def execute(
        self, job: ClaimedFinalizationJob, *, now: Instant, context: ActingContext
    ) -> BuildSubmissionResult:
        self.contexts.append(context)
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
        "version_compatibility": "26.1.x",
        "creators": ["Builder"],
        "restrictions": ["locational"],
        "restriction_proposals": ["Needs a new restriction"],
        "showcase_tags": ["compact"],
        "schematic_visibility": "reviewer_only",
    }


def _stored(
    origin: SubmissionOrigin,
    *,
    category: str = "other",
    answers: dict[str, JSONValue] | None = None,
) -> StoredDraft:
    """Build a draft at NOW; omitted or empty answers use the complete common answer set."""
    return StoredDraft(
        snapshot=DraftSnapshot(
            id=DRAFT_ID,
            owner_account_id=7,
            schema_id="build_submission.v1",
            schema_revision=2,
            category=category,
            answers=answers or _answers(),
        ),
        origin=origin,
        created_at=NOW,
        updated_at=NOW,
        expires_at=NOW.add(days=7, days_assumed_24h_ok=True),
        source_installation_id=INSTALLATION_ID if origin is SubmissionOrigin.PAPER else None,
    )


def _drafts(repository: FakeDraftRepository) -> SubmissionDraftService:
    """A draft service frozen at `NOW`, so a fixture's expiry never depends on the wall clock."""
    return SubmissionDraftService(
        CheckedInFormManifestRegistry(), now=lambda: NOW, uow_factory=partial(DraftScope, repository)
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
    draft = _stored(origin, category=category, answers=answers)
    if ingested:
        draft = replace(draft, inferred=True, inference_run_id=UUID(int=999))
    repository = FakeDraftRepository(draft)
    drafts = _drafts(repository)
    jobs = FakeFinalizationJobs()
    service = SubmissionFinalizationService(
        drafts,
        SubmissionPreparation(FakeArtifacts(readiness), FakeSponsors(sponsor)),
        uow_factory=partial(FinalizationScope, jobs, repository),
    )
    outcome = await service.submit(
        DRAFT_ID, context=ActingContext.for_actor(UserActor(account_id=7)), locale="en", now=NOW
    )
    assert not isinstance(outcome, DraftEditResult)
    return outcome, jobs


@pytest.mark.asyncio
@pytest.mark.parametrize("origin", [SubmissionOrigin.PAPER, SubmissionOrigin.FABRIC])
async def test_minecraft_origins_require_backend_verified_schematic(origin: SubmissionOrigin) -> None:
    result, jobs = await _submit(origin, SubmissionArtifactReadiness())

    assert result.status == DraftStatus.NEEDS_ATTENTION
    assert jobs.enqueued is None
    assert jobs.attention == (SubmissionAttentionIssue("schematic", SubmissionAttentionReason.SCHEMATIC_REQUIRED),)


@pytest.mark.asyncio
async def test_web_can_omit_schematic_and_enqueues_typed_payload() -> None:
    result, jobs = await _submit(
        SubmissionOrigin.WEB, SubmissionArtifactReadiness(), answers=_answers() | {"ai_generated": True}
    )

    assert result.status is FinalizationJobStatus.PENDING
    assert jobs.enqueued is not None
    assert jobs.enqueued.source_draft_id == DRAFT_ID
    assert jobs.enqueued.owner_account_id == 7
    assert jobs.enqueued.display_name == "Compact vault"
    assert not jobs.enqueued.ai_generated
    assert jobs.enqueued.category is SubmissionCategory.OTHER
    assert isinstance(jobs.enqueued.details, GeneralSubmissionDetails)
    assert jobs.enqueued.tags.restriction_keys == ("locational",)


@pytest.mark.asyncio
async def test_any_supplied_schematic_must_finish_server_validation() -> None:
    result, jobs = await _submit(
        SubmissionOrigin.DISCORD,
        SubmissionArtifactReadiness(schematic_state=SchematicArtifactState.PROCESSING),
    )

    assert result.status == DraftStatus.NEEDS_ATTENTION
    assert jobs.attention == (SubmissionAttentionIssue("schematic", SubmissionAttentionReason.SCHEMATIC_PROCESSING),)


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
async def test_paper_sponsor_request_snapshots_only_resolved_public_profile() -> None:
    sponsor = PublicSponsor(
        INSTALLATION_ID,
        display_name="Example server",
        address="play.example.test",
        description="Public description",
        website_url="https://example.test/server",
    )
    answers = _answers() | {"sponsor_attribution": True}

    result, jobs = await _submit(
        SubmissionOrigin.PAPER,
        SubmissionArtifactReadiness(
            schematic_state=SchematicArtifactState.READY,
            schematic_id=SCHEMATIC_ID,
        ),
        answers=answers,
        sponsor=sponsor,
    )

    assert result.status is FinalizationJobStatus.PENDING
    assert jobs.enqueued is not None
    assert jobs.enqueued.source_installation_id == INSTALLATION_ID
    assert jobs.enqueued.sponsor == sponsor
    assert encode_submission(jobs.enqueued)["payload_schema"] == 1


@pytest.mark.asyncio
async def test_non_attributed_paper_payload_stays_schema_two_and_retains_new_origin() -> None:
    result, jobs = await _submit(
        SubmissionOrigin.PAPER,
        SubmissionArtifactReadiness(
            schematic_state=SchematicArtifactState.READY,
            schematic_id=SCHEMATIC_ID,
        ),
    )

    assert result.status is FinalizationJobStatus.PENDING
    assert jobs.enqueued is not None
    encoded = encode_submission(jobs.enqueued)
    decoded = decode_submission(encoded)
    assert encoded["payload_schema"] == 1
    assert decoded.source_installation_id == INSTALLATION_ID
    assert decoded.sponsor_attribution is False


@pytest.mark.asyncio
async def test_unavailable_paper_sponsor_returns_stable_attention() -> None:
    answers = _answers() | {"sponsor_attribution": True}

    result, jobs = await _submit(
        SubmissionOrigin.PAPER,
        SubmissionArtifactReadiness(
            schematic_state=SchematicArtifactState.READY,
            schematic_id=SCHEMATIC_ID,
        ),
        answers=answers,
    )

    assert result.status == DraftStatus.NEEDS_ATTENTION
    assert jobs.enqueued is None
    assert jobs.attention == (
        SubmissionAttentionIssue("sponsor_attribution", SubmissionAttentionReason.SPONSOR_UNAVAILABLE),
    )


@pytest.mark.asyncio
async def test_public_license_and_rights_are_retained() -> None:
    answers = _answers() | {
        "schematic_visibility": "public_download",
        "schematic_license": "cc_by_sa_4_0",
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
    assert jobs.enqueued.schematic_policy.license.value == "cc_by_sa_4_0"
    assert jobs.enqueued.schematic_policy.rights_attested is True


@pytest.mark.asyncio
async def test_door_dimensions_patterns_and_timings_are_typed() -> None:
    answers = _answers() | {
        "opening_width": 2,
        "opening_height": 3,
        "opening_depth": 1,
        "door_orientation": "skydoor",
        "patterns": ["seamless"],
        "pattern_proposals": ["Novel layout"],
        "opening_time": 8,
        "visible_opening_time": 4,
        "closing_time": 9,
        "visible_closing_time": 5,
    }
    _, jobs = await _submit(
        SubmissionOrigin.WEB,
        SubmissionArtifactReadiness(),
        category="door",
        answers=answers,
    )

    assert jobs.enqueued is not None
    assert isinstance(jobs.enqueued.details, DoorSubmissionDetails)
    assert jobs.enqueued.details.opening.width == 2
    assert jobs.enqueued.details.pattern_keys == ("seamless",)
    assert jobs.enqueued.details.timing.visible_closing == 5


@pytest.mark.asyncio
async def test_extender_movement_patterns_and_timings_are_typed() -> None:
    answers = _answers() | {
        "movement_orientation": "vertical_up",
        "extension_length": 12,
        "patterns": ["double_extender"],
        "extension_time": 6,
        "retraction_time": 7,
    }
    _, jobs = await _submit(
        SubmissionOrigin.WEB,
        SubmissionArtifactReadiness(),
        category="extender",
        answers=answers,
    )

    assert jobs.enqueued is not None
    assert isinstance(jobs.enqueued.details, ExtenderSubmissionDetails)
    assert jobs.enqueued.details.extension_length == 12
    assert jobs.enqueued.details.pattern_keys == ("double_extender",)
    assert jobs.enqueued.details.timing.retraction == 7


@pytest.mark.asyncio
@pytest.mark.parametrize("category", ["utility", "entrance", "other"])
async def test_general_categories_share_an_explicit_empty_details_value(category: str) -> None:
    _, jobs = await _submit(
        SubmissionOrigin.WEB,
        SubmissionArtifactReadiness(),
        category=category,
    )

    assert jobs.enqueued is not None
    assert jobs.enqueued.category.value == category
    assert isinstance(jobs.enqueued.details, GeneralSubmissionDetails)


@pytest.mark.asyncio
async def test_manifest_failures_are_retained_as_stable_attention_codes() -> None:
    answers = _answers()
    del answers["source_version"]
    result, jobs = await _submit(SubmissionOrigin.WEB, SubmissionArtifactReadiness(), answers=answers)

    assert result.status == DraftStatus.NEEDS_ATTENTION
    assert SubmissionAttentionIssue("source_version", SubmissionAttentionReason.REQUIRED) in jobs.attention


@pytest.mark.asyncio
async def test_status_rechecks_draft_ownership_before_returning_job() -> None:
    repository = FakeDraftRepository(_stored(SubmissionOrigin.WEB))
    drafts = _drafts(repository)
    jobs = FakeFinalizationJobs()
    jobs.snapshot = _snapshot(FinalizationJobStatus.PENDING)
    service = SubmissionFinalizationService(
        drafts,
        SubmissionPreparation(FakeArtifacts(SubmissionArtifactReadiness())),
        uow_factory=partial(FinalizationScope, jobs, repository),
    )

    assert await service.status(DRAFT_ID, context=ActingContext.for_actor(UserActor(account_id=7))) == jobs.snapshot

    with pytest.raises(DraftAccessDeniedError):
        await service.status(DRAFT_ID, context=ActingContext.for_actor(UserActor(account_id=8)))
    with pytest.raises(DraftAccessDeniedError):
        await service.attempt(DRAFT_ID, JOB_ID, context=ActingContext.for_actor(UserActor(account_id=8)))
    with pytest.raises(DraftAccessDeniedError):
        await service.attempts(DRAFT_ID, context=ActingContext.for_actor(UserActor(account_id=8)))
    assert (
        await service.attempt(DRAFT_ID, JOB_ID, context=ActingContext.for_actor(UserActor(account_id=7)))
        == jobs.snapshot
    )
    page = await service.attempts(DRAFT_ID, context=ActingContext.for_actor(UserActor(account_id=7)))
    assert page.items == (jobs.snapshot,)


async def _payload() -> NormalizedSubmission:
    repository = FakeDraftRepository(_stored(SubmissionOrigin.WEB))
    drafts = _drafts(repository)
    jobs = FakeFinalizationJobs()
    service = SubmissionFinalizationService(
        drafts,
        SubmissionPreparation(FakeArtifacts(SubmissionArtifactReadiness())),
        uow_factory=partial(FinalizationScope, jobs, repository),
    )

    await service.submit(DRAFT_ID, context=ActingContext.for_actor(UserActor(account_id=7)), locale="en", now=NOW)
    assert jobs.enqueued is not None
    return jobs.enqueued


@pytest.mark.asyncio
async def test_legacy_sponsor_request_is_refused_instead_of_silently_dropped() -> None:
    encoded = encode_submission(await _payload())
    encoded["payload_schema"] = 2
    encoded["sponsor_attribution"] = True

    with pytest.raises(DataIntegrityError, match="persisted normalized submission payload is invalid"):
        decode_submission(encoded)


@pytest.mark.asyncio
async def test_schema_one_round_trip() -> None:
    payload = await _payload()
    encoded = encode_submission(payload)

    assert encoded["payload_schema"] == 1
    assert encoded["sponsor_attribution"] is False
    assert encoded["source_installation_id"] is None
    assert encoded["sponsor"] is None
    assert decode_submission(encoded) == payload


@pytest.mark.asyncio
async def test_payload_codec_rejects_unknown_fields_and_type_coercion() -> None:
    encoded = encode_submission(await _payload())

    with pytest.raises(DataIntegrityError, match="persisted normalized submission payload is invalid"):
        decode_submission(encoded | {"unknown": "field"})

    with pytest.raises(DataIntegrityError, match="persisted normalized submission payload is invalid"):
        decode_submission(encoded | {"owner_account_id": True})


@pytest.mark.asyncio
async def test_schema_one_requires_consistent_sponsor_attribution() -> None:
    sponsor = PublicSponsor(INSTALLATION_ID, display_name="Example server")
    _, jobs = await _submit(
        SubmissionOrigin.PAPER,
        SubmissionArtifactReadiness(
            schematic_state=SchematicArtifactState.READY,
            schematic_id=SCHEMATIC_ID,
        ),
        answers=_answers() | {"sponsor_attribution": True},
        sponsor=sponsor,
    )
    assert jobs.enqueued is not None
    encoded = encode_submission(jobs.enqueued)
    assert decode_submission(encoded) == jobs.enqueued

    with pytest.raises(DataIntegrityError, match="persisted normalized submission payload is invalid"):
        decode_submission(encoded | {"sponsor_attribution": False})

    with pytest.raises(DataIntegrityError, match="persisted normalized submission payload is invalid"):
        decode_submission(encoded | {"sponsor": None})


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
    worker = SubmissionFinalizationWorker(executor, uow_factory=partial(FinalizationScope, jobs))

    await worker.process_batch(now=NOW, context=ActingContext.worker("test-worker"))

    assert executor.payloads == [payload]
    assert executor.contexts[0].effective == WorkerActor(worker_name="submission-finalization")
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

    await worker.process_batch(now=NOW, context=ActingContext.worker("test-worker"))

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

    await worker.process_batch(now=NOW, context=ActingContext.worker("test-worker"))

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
    service = SubmissionFinalizationService(
        _drafts(repository), SubmissionPreparation(artifacts), uow_factory=partial(FinalizationScope, jobs, repository)
    )
    waiting = await service.submit(
        DRAFT_ID, context=ActingContext.for_actor(UserActor(account_id=7)), locale="en", now=NOW
    )
    assert isinstance(waiting, DraftPreparationSnapshot)
    assert waiting.waiting_for_artifacts is True
    assert jobs.enqueued is None

    jobs.waiting_drafts = (replace(draft, submission_actor_account_id=7),)
    artifacts.readiness = SubmissionArtifactReadiness()
    await service.resume_waiting(now=NOW.add(seconds=31), context=ActingContext.worker("test-worker"))
    assert jobs.enqueued is not None
    assert jobs.enqueued_expiry == draft.expires_at


async def test_edit_after_wait_reservation_prevents_automatic_submission() -> None:
    draft = _stored(SubmissionOrigin.WEB)
    repository = FakeDraftRepository(replace(draft, snapshot=replace(draft.snapshot, revision=1)))
    jobs = FakeFinalizationJobs()
    jobs.waiting_drafts = (replace(draft, submission_actor_account_id=7),)
    service = SubmissionFinalizationService(
        _drafts(repository),
        SubmissionPreparation(FakeArtifacts(SubmissionArtifactReadiness())),
        uow_factory=partial(FinalizationScope, jobs, repository),
    )
    await service.resume_waiting(now=NOW, context=ActingContext.worker("test-worker"))
    assert jobs.enqueued is None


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


@pytest.mark.parametrize("category", ["door", "extender", "other"])
@pytest.mark.parametrize("ingested", [False, True])
async def test_only_ingested_drafts_may_omit_metadata(category: str, ingested: bool) -> None:
    result, jobs = await _submit(
        SubmissionOrigin.DISCORD,
        SubmissionArtifactReadiness(),
        category=category,
        answers={"ai_generated": True, "schematic_visibility": "reviewer_only"},
        ingested=ingested,
    )
    if ingested:
        assert result.status is FinalizationJobStatus.PENDING
        assert jobs.enqueued is not None
        assert jobs.enqueued.ai_generated is True
        assert jobs.enqueued.creators == ()
        assert jobs.enqueued.source_version is None
        assert decode_submission(encode_submission(jobs.enqueued)) == jobs.enqueued
    else:
        assert result.status is DraftStatus.NEEDS_ATTENTION
        assert jobs.enqueued is None
        assert any(issue.field_id == "creators" for issue in jobs.attention)


@pytest.mark.parametrize(
    ("answers", "field", "reason"),
    [
        ({"opening_width": -1}, "opening_width", SubmissionAttentionReason.BELOW_MINIMUM),
        ({"door_orientation": "sideways"}, "door_orientation", SubmissionAttentionReason.UNKNOWN_OPTION),
        ({"creators": [""]}, "creators", SubmissionAttentionReason.TOO_SHORT),
        ({"schematic_visibility": "public_download"}, "rights_attestation", SubmissionAttentionReason.REQUIRED),
    ],
)
async def test_ingestion_still_rejects_invalid_values_and_requires_publication_rights(
    answers: dict[str, JSONValue],
    field: str,
    reason: SubmissionAttentionReason,
) -> None:
    result, jobs = await _submit(
        SubmissionOrigin.DISCORD, SubmissionArtifactReadiness(), category="door", answers=answers, ingested=True
    )
    assert result.status is DraftStatus.NEEDS_ATTENTION
    assert SubmissionAttentionIssue(field, reason) in jobs.attention
    assert jobs.enqueued is None


async def test_ingested_expansion_reaches_the_durable_finalization_payload() -> None:
    document = expansion_document()
    draft = replace(
        _stored(
            SubmissionOrigin.DISCORD,
            category="door",
            answers={"ai_generated": True, "schematic_visibility": "reviewer_only"},
        ),
        inferred=True,
        inference_run_id=UUID(int=999),
        door_expansion=document,
    )
    repository = FakeDraftRepository(draft)
    jobs = FakeFinalizationJobs()
    service = SubmissionFinalizationService(
        _drafts(repository),
        SubmissionPreparation(FakeArtifacts(SubmissionArtifactReadiness())),
        uow_factory=partial(FinalizationScope, jobs, repository),
    )
    await service.submit(DRAFT_ID, context=ActingContext.for_actor(UserActor(account_id=7)), locale="en", now=NOW)
    assert jobs.enqueued is not None
    assert isinstance(jobs.enqueued.details, DoorSubmissionDetails)
    assert jobs.enqueued.details.expansion == document
    assert encode_submission(jobs.enqueued)["payload_schema"] == 1


async def test_finalization_payload_reads_original_tag_key() -> None:
    payload = await _payload()
    encoded = encode_submission(payload)
    encoded[LEGACY_TAGS_FIELD] = encoded.pop("tags")

    assert decode_submission(encoded) == payload
