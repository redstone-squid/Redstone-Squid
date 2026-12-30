"""Finalization state transitions, payload integrity, and claim ownership against PostgreSQL."""

import asyncio
from dataclasses import replace
from functools import partial
from uuid import UUID

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from whenever import Instant

from squid.bootstrap.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.accounts.models import Account
from squid.core.builds.domain import BuildSpec
from squid.core.builds.domain.credits import name_credits
from squid.core.builds.domain.models import BuildKind
from squid.core.builds.form import SubmissionOrigin
from squid.core.media.domain import MediaKind
from squid.core.media.domain.jobs import MediaJobStatus
from squid.core.media.models import MediaProcessingJobRecord, MediaUploadRecord
from squid.core.pagination import FIRST_PAGE
from squid.core.submissions.application import StoredDraft
from squid.core.submissions.domain import (
    DraftChange,
    DraftChangeKey,
    DraftSnapshot,
    DraftStatus,
    FieldOperation,
    FieldOperationKind,
    FinalizationJobStatus,
    FinalizedBuild,
    NormalizedSubmission,
    SchematicRightsPolicy,
    SubmissionAttentionIssue,
    SubmissionAttentionReason,
    SubmissionSchematicVisibility,
    SubmissionTags,
    VerifiedSubmissionArtifacts,
)
from squid.core.submissions.errors import DraftArtifactsChangedError, DraftNotFoundError, DraftStateConflictError
from squid.core.submissions.infrastructure.finalization_payloads import (
    decode_submission,
)
from squid.core.submissions.infrastructure.finalization_repository import (
    PostgresFinalizationJobRepository,
)
from squid.core.submissions.models.entities import (
    SubmissionDraft,
)
from squid.core.submissions.models.finalization import (
    SubmissionFinalizationInput,
    SubmissionFinalizationJob,
    SubmissionFinalizationResult,
)
from tests.support.database import TEST_WORKER
from tests.support.submission_targets import claim_submission
from tests.support.unit_of_work import transact

pytestmark = pytest.mark.asyncio

DRAFT_ID = UUID("00000000-0000-4000-8000-000000000501")
NOW = Instant.parse_iso("2026-08-11T18:00:00Z")


@pytest.fixture
async def stored_draft(migrated_session_factory: async_sessionmaker[AsyncSession]) -> StoredDraft:
    async with migrated_session_factory.begin() as session:
        account = Account()
        session.add(account)
        await session.flush()
        account_id = account.id
    draft = StoredDraft(
        snapshot=DraftSnapshot(
            id=DRAFT_ID,
            owner_account_id=account_id,
            schema_id="build_submission.v1",
            schema_revision=2,
            category="other",
            answers={"source_version": "26.1.2"},
        ),
        origin=SubmissionOrigin.WEB,
        created_at=NOW,
        updated_at=NOW,
        expires_at=NOW.add(days=7, days_assumed_24h_ok=True),
    )
    await transact(
        partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER),
        lambda uow: uow.submission_drafts.create(draft),
        commit=True,
    )
    return draft


def _payload(draft: StoredDraft, *media_upload_ids: UUID) -> NormalizedSubmission:
    return NormalizedSubmission(
        source_draft_id=draft.snapshot.id,
        owner_account_id=draft.snapshot.owner_account_id,
        origin=draft.origin,
        schema_id=draft.snapshot.schema_id,
        schema_revision=draft.snapshot.schema_revision,
        spec=BuildSpec(
            category=BuildKind.OTHER,
            display_name="Test build",
            credits=tuple(name_credits(["Builder"], legacy=True)),
            dimensions=(3, 4, 5),
        ),
        source_version="26.1.2",
        tags=SubmissionTags(restriction_keys=("locational",)),
        schematic_policy=SchematicRightsPolicy(
            visibility=SubmissionSchematicVisibility.REVIEWER_ONLY,
            license=None,
            rights_attested=False,
        ),
        ai_generated=False,
        sponsor_attribution=False,
        artifacts=VerifiedSubmissionArtifacts(normalized_media_upload_ids=media_upload_ids),
    )


async def test_enqueue_claim_fence_and_completion_are_atomic(
    stored_draft: StoredDraft,
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    repository = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)
    payload = _payload(stored_draft)
    expires_at = NOW.add(days=7, days_assumed_24h_ok=True)

    first = await transact(
        repository,
        lambda uow: uow.finalization_jobs.enqueue(
            stored_draft,
            payload,
            actor_account_id=stored_draft.snapshot.owner_account_id,
            now=NOW,
            expires_at=expires_at,
        ),
        commit=True,
    )
    replay = await transact(
        repository,
        lambda uow: uow.finalization_jobs.enqueue(
            replace(stored_draft, snapshot=replace(stored_draft.snapshot, status=DraftStatus.PROCESSING)),
            payload,
            actor_account_id=replace(
                stored_draft, snapshot=replace(stored_draft.snapshot, status=DraftStatus.PROCESSING)
            ).snapshot.owner_account_id,
            now=NOW,
            expires_at=expires_at,
        ),
        commit=True,
    )
    claim = await claim_submission(repository, now=NOW)
    stale = replace(claim, claim_token=UUID("00000000-0000-4000-8000-000000000599"))
    result = FinalizedBuild(41)

    assert first.job_id == replay.job_id
    assert claim.payload == payload
    async with migrated_session_factory.begin() as session:
        assert await PostgresFinalizationJobRepository(lambda: session).complete(stale, result, now=NOW) is False
        assert await PostgresFinalizationJobRepository(lambda: session).complete(claim, result, now=NOW) is True

    completed = await transact(repository, lambda uow: uow.finalization_jobs.get(DRAFT_ID))
    assert completed is not None
    assert completed.status is FinalizationJobStatus.COMPLETED
    assert completed.result == result
    async with migrated_session_factory() as session:
        draft_status = await session.scalar(select(SubmissionDraft.status).where(SubmissionDraft.id == DRAFT_ID))
        receipt = await session.get(SubmissionFinalizationResult, first.job_id)
    assert draft_status == DraftStatus.SUBMITTED.value
    assert receipt is not None
    assert receipt.build_id == 41


async def _store_media(
    session_factory: async_sessionmaker[AsyncSession],
    upload_id: UUID,
    status: MediaJobStatus | None,
) -> None:
    source = b"raw-image"
    async with session_factory.begin() as session:
        session.add(
            MediaUploadRecord(
                id=upload_id,
                draft_id=DRAFT_ID,
                kind=MediaKind.IMAGE,
                source_content_type="image/jpeg",
                source_byte_size=len(source),
                source_sha256="a" * 64,
                source_object_key=f"media/raw/{upload_id}/{'a' * 64}",
            )
        )
        await session.flush()
        if status is not None:
            session.add(
                MediaProcessingJobRecord(
                    upload_id=upload_id,
                    status=status,
                    completed_at=NOW if status is MediaJobStatus.COMPLETED else None,
                    dead_at=NOW if status is MediaJobStatus.DEAD else None,
                    discarded_at=NOW if status is MediaJobStatus.DISCARDED else None,
                )
            )


async def test_enqueue_rechecks_exact_completed_media_set_after_assessment(
    stored_draft: StoredDraft,
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    repository = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)
    media_id = UUID("00000000-0000-4000-8000-000000000511")
    payload_before_concurrent_upload = _payload(stored_draft)
    await _store_media(migrated_session_factory, media_id, MediaJobStatus.COMPLETED)

    with pytest.raises(DraftArtifactsChangedError):
        await transact(
            repository,
            lambda uow: uow.finalization_jobs.enqueue(
                stored_draft,
                payload_before_concurrent_upload,
                actor_account_id=stored_draft.snapshot.owner_account_id,
                now=NOW,
                expires_at=NOW.add(days=7, days_assumed_24h_ok=True),
            ),
            commit=True,
        )

    assert await transact(repository, lambda uow: uow.finalization_jobs.get(DRAFT_ID)) is None
    async with migrated_session_factory() as session:
        status = await session.scalar(select(SubmissionDraft.status).where(SubmissionDraft.id == DRAFT_ID))
    assert status == DraftStatus.EDITING.value


async def test_delete_and_enqueue_race_cannot_remove_a_processing_draft(
    stored_draft: StoredDraft,
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    finalizations = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)
    drafts = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)
    # Let both transactions settle: whichever loses must report the resulting draft state.
    enqueue_result, delete_result = await asyncio.gather(
        transact(
            finalizations,
            lambda uow: uow.finalization_jobs.enqueue(
                stored_draft,
                _payload(stored_draft),
                actor_account_id=stored_draft.snapshot.owner_account_id,
                now=NOW,
                expires_at=NOW.add(days=7, days_assumed_24h_ok=True),
            ),
            commit=True,
        ),
        transact(
            drafts,
            lambda uow: uow.submission_drafts.delete_owned(DRAFT_ID, stored_draft.snapshot.owner_account_id),
            commit=True,
        ),
        return_exceptions=True,
    )

    if isinstance(enqueue_result, BaseException):
        assert isinstance(enqueue_result, DraftNotFoundError)
        assert delete_result is True
        assert await transact(finalizations, lambda uow: uow.finalization_jobs.get(DRAFT_ID)) is None
    else:
        assert enqueue_result.status is FinalizationJobStatus.PENDING
        assert isinstance(delete_result, DraftStateConflictError)
        assert await transact(drafts, lambda uow: uow.submission_drafts.get(DRAFT_ID)) is not None


async def test_retry_retains_failed_payload_and_rejects_its_stale_completion(
    stored_draft: StoredDraft,
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    repository = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)
    expiry = NOW.add(days=7, days_assumed_24h_ok=True)
    payload = _payload(stored_draft)
    first = await transact(
        repository,
        lambda uow: uow.finalization_jobs.enqueue(
            stored_draft, payload, actor_account_id=stored_draft.snapshot.owner_account_id, now=NOW, expires_at=expiry
        ),
        commit=True,
    )
    claim = await claim_submission(repository, now=NOW)
    issue = SubmissionAttentionIssue("source_version", SubmissionAttentionReason.UNKNOWN_OPTION)
    await transact(
        repository,
        lambda uow: uow.finalization_jobs.needs_attention(claim, (issue,), now=NOW, expires_at=expiry),
        commit=True,
    )

    repaired = replace(stored_draft, snapshot=replace(stored_draft.snapshot, status=DraftStatus.NEEDS_ATTENTION))
    second = await transact(
        repository,
        lambda uow: uow.finalization_jobs.enqueue(
            repaired,
            replace(payload, spec=replace(payload.spec, description="corrected")),
            actor_account_id=repaired.snapshot.owner_account_id,
            now=NOW,
            expires_at=expiry,
        ),
        commit=True,
    )

    assert second.job_id != first.job_id
    async with migrated_session_factory.begin() as session:
        assert (
            await PostgresFinalizationJobRepository(lambda: session).complete(claim, FinalizedBuild(41), now=NOW)
            is False
        )
    latest = await transact(repository, lambda uow: uow.finalization_jobs.get(DRAFT_ID))
    assert latest is not None
    assert latest.job_id == second.job_id
    history = await transact(
        repository, lambda uow: uow.finalization_jobs.list_attempts(DRAFT_ID, selector=FIRST_PAGE, page_size=1)
    )
    assert [item.job_id for item in history.items] == [second.job_id]
    assert history.total == 2
    assert history.next is not None
    next_page = history.next.selector()
    older = await transact(
        repository,
        lambda uow: uow.finalization_jobs.list_attempts(DRAFT_ID, selector=next_page, page_size=1),
    )
    assert [item.job_id for item in older.items] == [first.job_id]
    assert older.prev is not None
    prev_page = older.prev.selector()
    newer = await transact(
        repository,
        lambda uow: uow.finalization_jobs.list_attempts(DRAFT_ID, selector=prev_page, page_size=1),
    )
    assert [item.job_id for item in newer.items] == [second.job_id]
    retained = await transact(repository, lambda uow: uow.finalization_jobs.get_attempt(DRAFT_ID, first.job_id))
    assert retained is not None
    assert retained.issues == (issue,)
    assert await transact(repository, lambda uow: uow.finalization_jobs.get_attempt(UUID(int=1), first.job_id)) is None
    async with migrated_session_factory() as session:
        previous = await session.get(SubmissionFinalizationJob, first.job_id)
        current = await session.get(SubmissionFinalizationJob, second.job_id)
        previous_input = await session.get(SubmissionFinalizationInput, first.job_id)
        current_input = await session.get(SubmissionFinalizationInput, second.job_id)
        assert previous is not None
        assert current is not None
        assert previous_input is not None
        assert current_input is not None
        assert previous.status is FinalizationJobStatus.NEEDS_ATTENTION
        assert previous.payload is not None
        assert current.payload is not None
        assert decode_submission(previous.payload).spec.description == payload.spec.description
        assert decode_submission(current.payload).spec.description == "corrected"
        assert previous_input.payload == previous.payload
        assert current_input.payload == current.payload
        assert previous_input.payload_sha256 == first.input_sha256
        assert current_input.payload_sha256 == second.input_sha256
        assert (previous.attempt_number, current.attempt_number) == (1, 2)


async def test_unexpected_failures_dead_letter_without_deleting_draft(
    stored_draft: StoredDraft,
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    repository = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)
    expires_at = NOW.add(days=7, days_assumed_24h_ok=True)
    await transact(
        repository,
        lambda uow: uow.finalization_jobs.enqueue(
            stored_draft,
            _payload(stored_draft),
            actor_account_id=stored_draft.snapshot.owner_account_id,
            now=NOW,
            expires_at=expires_at,
        ),
        commit=True,
    )
    first = await claim_submission(repository, now=NOW)

    retry = await transact(
        repository,
        lambda uow: uow.finalization_jobs.fail(
            first, "RuntimeError", now=NOW, retry_at=NOW.add(seconds=2), expires_at=expires_at, max_attempts=2
        ),
        commit=True,
    )
    assert retry.dead is False
    assert (
        await transact(repository, lambda uow: uow.finalization_jobs.claim_next(now=NOW.add(seconds=1)), commit=True)
        is None
    )
    second = await claim_submission(repository, now=NOW.add(seconds=2))
    dead = await transact(
        repository,
        lambda uow: uow.finalization_jobs.fail(
            second,
            "RuntimeError",
            now=NOW.add(seconds=2),
            retry_at=NOW.add(seconds=4),
            expires_at=expires_at,
            max_attempts=2,
        ),
        commit=True,
    )

    assert dead.dead is True
    snapshot = await transact(repository, lambda uow: uow.finalization_jobs.get(DRAFT_ID))
    assert snapshot is not None
    assert snapshot.status is FinalizationJobStatus.DEAD
    assert snapshot.issues == (SubmissionAttentionIssue("submission", SubmissionAttentionReason.RETRY_EXHAUSTED),)
    async with migrated_session_factory() as session:
        draft = await session.get(SubmissionDraft, DRAFT_ID)
    assert draft is not None
    assert draft.status is DraftStatus.NEEDS_ATTENTION


async def test_attachment_wait_reservation_recovers_and_never_creates_an_attempt(
    stored_draft: StoredDraft,
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    jobs = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)
    await transact(
        jobs,
        lambda uow: uow.finalization_jobs.record_preparation_attention(
            stored_draft,
            (SubmissionAttentionIssue("schematic", SubmissionAttentionReason.SCHEMATIC_PROCESSING),),
            actor_account_id=stored_draft.snapshot.owner_account_id,
            now=NOW,
            expires_at=stored_draft.expires_at,
            waiting_for_artifacts=True,
        ),
        commit=True,
    )
    assert (
        await transact(jobs, lambda uow: uow.finalization_jobs.reserve_preparations(now=NOW, limit=1), commit=True)
        == ()
    )
    (reserved,) = await transact(
        jobs, lambda uow: uow.finalization_jobs.reserve_preparations(now=NOW.add(seconds=30), limit=1), commit=True
    )
    assert reserved.snapshot.id == DRAFT_ID
    assert reserved.preparation_retry_at == NOW.add(seconds=60)
    assert reserved.expires_at == stored_draft.expires_at
    assert (
        await transact(
            jobs, lambda uow: uow.finalization_jobs.reserve_preparations(now=NOW.add(seconds=30), limit=1), commit=True
        )
        == ()
    )
    recovered = await transact(
        jobs, lambda uow: uow.finalization_jobs.reserve_preparations(now=NOW.add(seconds=60), limit=1), commit=True
    )
    assert len(recovered) == 1
    attempts = await transact(
        jobs, lambda uow: uow.finalization_jobs.list_attempts(DRAFT_ID, selector=FIRST_PAGE, page_size=10)
    )
    assert attempts.items == ()
    changed = await transact(
        partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER),
        lambda uow: uow.submission_drafts.apply_change(
            DRAFT_ID,
            stored_draft.snapshot.owner_account_id,
            DraftChange(
                base_revision=0,
                client_instance_id="test",
                idempotency_key=DraftChangeKey("edit-waiting-draft"),
                operations=(FieldOperation(UUID(int=10), "source_version", FieldOperationKind.SET, "26.1.2"),),
            ),
            updated_at=NOW.add(seconds=61),
            expires_at=stored_draft.expires_at,
        ),
        commit=True,
    )
    assert changed.draft.preparation_retry_at is None
    assert changed.draft.preparation_issues == ()
    expires_at = stored_draft.expires_at
    assert expires_at is not None
    assert (
        await transact(
            jobs, lambda uow: uow.finalization_jobs.reserve_preparations(now=NOW.add(seconds=90), limit=1), commit=True
        )
        == ()
    )
    assert (
        await transact(
            jobs,
            lambda uow: uow.finalization_jobs.reserve_preparations(now=expires_at, limit=1),
            commit=True,
        )
        == ()
    )
