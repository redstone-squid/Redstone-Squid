"""Finalization state transitions, payload integrity, and claim ownership against PostgreSQL."""

import asyncio
import copy
import runpy
from dataclasses import replace
from functools import partial
from uuid import UUID, uuid4

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import delete, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import Session
from whenever import Instant

from squid.bootstrap.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.accounts.models import Account
from squid.core.builds.domain import BuildCategory, BuildSpec
from squid.core.builds.domain.credits import name_credits
from squid.core.builds.form import SubmissionOrigin
from squid.core.errors import DataIntegrityError
from squid.core.media.domain import MediaKind
from squid.core.media.domain.jobs import MediaJobStatus
from squid.core.media.models import MediaProcessingJobRecord, MediaUploadRecord
from squid.core.pagination import FIRST_PAGE
from squid.core.submissions.application import DraftPreparationSnapshot, StoredDraft
from squid.core.submissions.application.finalization import ClaimedFinalizationJob, SubmissionFinalizationWorker
from squid.core.submissions.domain import (
    BuildSubmissionRejected,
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
    encode_submission,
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
from squid.core.submissions.payload_integrity import submission_payload_digest
from squid.worker.queue_health import QUEUE_HEALTH_STATEMENT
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
            category=BuildCategory.OTHER,
            display_name="Test build",
            credits=tuple(name_credits(["Builder"], legacy=True)),
            dimensions=(3, 4, 5),
            versions=("26.1.2",),
        ),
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


@pytest.mark.parametrize("damage", ["job_digest", "input_digest", "missing_input", "schema", "nil_job_id"])
async def test_worker_dead_letters_damaged_input_and_processes_next_draft(
    damage: str,
    stored_draft: StoredDraft,
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    repository = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)
    await transact(
        repository,
        lambda uow: uow.finalization_jobs.enqueue(
            stored_draft,
            _payload(stored_draft),
            actor_account_id=stored_draft.snapshot.owner_account_id,
            now=NOW,
            expires_at=NOW.add(days=7, days_assumed_24h_ok=True),
        ),
        commit=True,
    )
    healthy = replace(stored_draft, snapshot=replace(stored_draft.snapshot, id=uuid4()))
    await transact(repository, lambda uow: uow.submission_drafts.create(healthy), commit=True)
    async with repository() as uow:
        await uow.finalization_jobs.enqueue(
            healthy,
            _payload(healthy),
            now=NOW.add(seconds=1),
            expires_at=healthy.expires_at,
            actor_account_id=healthy.snapshot.owner_account_id,
        )
        await uow.commit()
    async with migrated_session_factory.begin() as session:
        bad_job = await session.scalar(
            select(SubmissionFinalizationJob).where(SubmissionFinalizationJob.draft_id == DRAFT_ID)
        )
        assert bad_job is not None
        # Historical corruption must be readable even though current writes protect retained inputs.
        await session.execute(
            text("ALTER TABLE submission_finalization_inputs DISABLE TRIGGER submission_finalization_inputs_immutable")
        )
        if damage == "job_digest":
            bad_job.payload_sha256 = "0" * 64
        elif damage == "input_digest":
            await session.execute(
                update(SubmissionFinalizationInput)
                .where(SubmissionFinalizationInput.job_id == bad_job.id)
                .values(payload_sha256="0" * 64)
            )
        elif damage in {"nil_job_id", "missing_input"}:
            await session.execute(
                delete(SubmissionFinalizationInput).where(SubmissionFinalizationInput.job_id == bad_job.id)
            )
            if damage == "nil_job_id":
                bad_job.id = UUID(int=0)
                await session.flush()
                assert bad_job.payload is not None
                assert bad_job.payload_sha256 is not None
                session.add(
                    SubmissionFinalizationInput(
                        job_id=bad_job.id,
                        payload=bad_job.payload,
                        payload_sha256=bad_job.payload_sha256,
                        created_at=NOW,
                    )
                )
                await session.flush()
        else:
            malformed: dict[str, object] = {"payload_schema": -1}
            bad_job.payload = malformed
            bad_job.payload_sha256 = submission_payload_digest(malformed)
        await session.execute(
            text("ALTER TABLE submission_finalization_inputs ENABLE TRIGGER submission_finalization_inputs_immutable")
        )

    class Reviewer:
        async def execute(self, job: ClaimedFinalizationJob, *, now: Instant) -> BuildSubmissionRejected:
            assert job.draft_id == healthy.snapshot.id
            return BuildSubmissionRejected(
                (SubmissionAttentionIssue("submission", SubmissionAttentionReason.TARGET_REJECTED),)
            )

    await SubmissionFinalizationWorker(Reviewer(), uow_factory=repository).process_batch(now=NOW.add(seconds=1))
    async with repository() as uow:
        damaged = await uow.finalization_jobs.get(DRAFT_ID)
        good = await uow.finalization_jobs.get(healthy.snapshot.id)
    assert damaged is not None
    assert damaged.status is FinalizationJobStatus.DEAD
    assert damaged.attempts == 1
    assert damaged.last_error == "DataIntegrityError"
    assert good is not None
    assert good.status is FinalizationJobStatus.NEEDS_ATTENTION
    if damage in {"input_digest", "missing_input"}:
        assert damaged.input_sha256 is None


async def test_queue_health_tracks_the_finalization_lease(
    stored_draft: StoredDraft,
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    repository = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)
    now = Instant.now()
    async with repository() as uow:
        await uow.finalization_jobs.enqueue(
            stored_draft,
            _payload(stored_draft),
            now=now.subtract(minutes=10),
            expires_at=stored_draft.expires_at,
            actor_account_id=stored_draft.snapshot.owner_account_id,
        )
        await uow.commit()

    async def counts() -> tuple[int, int, int]:
        async with migrated_session_factory() as session:
            rows = await session.execute(QUEUE_HEALTH_STATEMENT)
            row = next(row for row in rows if row.queue == "submission_finalization")
            return row.ready, row.in_flight, row.dead_letters

    assert await counts() == (1, 0, 0)
    expired = await claim_submission(repository, now=now.subtract(minutes=6))
    assert await counts() == (1, 0, 0)
    active = await claim_submission(repository, now=now)
    assert active.claim_token != expired.claim_token
    assert await counts() == (0, 1, 0)
    async with repository() as uow:
        assert await uow.finalization_jobs.load_claim(expired) is None
        await uow.finalization_jobs.fail(
            active, "integrity", now=now, retry_at=None, expires_at=now.add(hours=1), max_attempts=3
        )
        await uow.commit()
    assert await counts() == (0, 0, 1)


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


@pytest.mark.parametrize("status", [MediaJobStatus.PENDING, MediaJobStatus.DEAD, MediaJobStatus.DISCARDED, None])
async def test_enqueue_requires_every_payload_media_id_to_remain_completed(
    stored_draft: StoredDraft,
    migrated_session_factory: async_sessionmaker[AsyncSession],
    status: MediaJobStatus | None,
) -> None:
    repository = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)
    media_id = UUID("00000000-0000-4000-8000-000000000512")
    await _store_media(migrated_session_factory, media_id, status)

    with pytest.raises(DraftArtifactsChangedError):
        await transact(
            repository,
            lambda uow: uow.finalization_jobs.enqueue(
                stored_draft,
                _payload(stored_draft, media_id),
                actor_account_id=stored_draft.snapshot.owner_account_id,
                now=NOW,
                expires_at=NOW.add(days=7, days_assumed_24h_ok=True),
            ),
            commit=True,
        )


async def test_enqueue_accepts_an_exact_completed_media_snapshot(
    stored_draft: StoredDraft,
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    repository = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)
    media_id = UUID("00000000-0000-4000-8000-000000000513")
    await _store_media(migrated_session_factory, media_id, MediaJobStatus.COMPLETED)

    result = await transact(
        repository,
        lambda uow: uow.finalization_jobs.enqueue(
            stored_draft,
            _payload(stored_draft, media_id),
            actor_account_id=stored_draft.snapshot.owner_account_id,
            now=NOW,
            expires_at=NOW.add(days=7, days_assumed_24h_ok=True),
        ),
        commit=True,
    )

    assert result.status is FinalizationJobStatus.PENDING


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


async def test_preparation_attention_can_be_repaired_without_changing_revision(
    stored_draft: StoredDraft,
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    repository = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)
    expires_at = NOW.add(days=7, days_assumed_24h_ok=True)
    issue = SubmissionAttentionIssue("schematic", SubmissionAttentionReason.SCHEMATIC_PROCESSING)

    attention = await transact(
        repository,
        lambda uow: uow.finalization_jobs.record_preparation_attention(
            stored_draft,
            (issue,),
            actor_account_id=stored_draft.snapshot.owner_account_id,
            now=NOW,
            expires_at=expires_at,
        ),
        commit=True,
    )
    repaired_draft = replace(
        stored_draft,
        snapshot=replace(stored_draft.snapshot, status=DraftStatus.NEEDS_ATTENTION),
    )
    pending = await transact(
        repository,
        lambda uow: uow.finalization_jobs.enqueue(
            repaired_draft,
            _payload(repaired_draft),
            actor_account_id=repaired_draft.snapshot.owner_account_id,
            now=NOW.add(seconds=1),
            expires_at=expires_at.add(seconds=1),
        ),
        commit=True,
    )

    assert isinstance(attention, DraftPreparationSnapshot)
    assert attention.issues == (issue,)
    assert pending.status is FinalizationJobStatus.PENDING
    assert pending.issues == ()
    assert pending.attempt_number == 1
    current = await transact(
        partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER),
        lambda uow: uow.submission_drafts.get(DRAFT_ID),
    )
    assert current is not None
    assert current.preparation_issues == ()
    assert current.preparation_retry_at is None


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


async def test_repeated_preparation_issue_does_not_append_history(
    stored_draft: StoredDraft,
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    repository = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)
    expiry = NOW.add(days=7, days_assumed_24h_ok=True)
    issues = (SubmissionAttentionIssue("creators", SubmissionAttentionReason.REQUIRED),)
    first = await transact(
        repository,
        lambda uow: uow.finalization_jobs.record_preparation_attention(
            stored_draft, issues, actor_account_id=stored_draft.snapshot.owner_account_id, now=NOW, expires_at=expiry
        ),
        commit=True,
    )
    second = await transact(
        repository,
        lambda uow: uow.finalization_jobs.record_preparation_attention(
            stored_draft, issues, actor_account_id=stored_draft.snapshot.owner_account_id, now=NOW, expires_at=expiry
        ),
        commit=True,
    )

    assert first == second
    attempts = await transact(
        repository, lambda uow: uow.finalization_jobs.list_attempts(DRAFT_ID, selector=FIRST_PAGE, page_size=10)
    )
    assert attempts.items == ()


async def test_status_translates_malformed_attention_entries_to_data_integrity_error(
    stored_draft: StoredDraft,
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    repository = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)
    await transact(
        repository,
        lambda uow: uow.finalization_jobs.record_preparation_attention(
            stored_draft,
            (SubmissionAttentionIssue("schematic", SubmissionAttentionReason.SCHEMATIC_PROCESSING),),
            actor_account_id=stored_draft.snapshot.owner_account_id,
            now=NOW,
            expires_at=NOW.add(days=7, days_assumed_24h_ok=True),
        ),
        commit=True,
    )
    async with migrated_session_factory.begin() as session:
        # Deliberately bypass the typed shape to test corrupt persisted JSON.
        await session.execute(
            update(SubmissionDraft).where(SubmissionDraft.id == DRAFT_ID).values(preparation_issues=[42])  # pyrefly: ignore[bad-argument-type]
        )

    with pytest.raises(DataIntegrityError, match="attention issues"):
        await transact(
            partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER),
            lambda uow: uow.submission_drafts.get(DRAFT_ID),
        )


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


@pytest.mark.parametrize("corrupt_input", [False, True])
async def test_schema_reset_rewrites_both_payloads_and_digests_atomically(
    stored_draft: StoredDraft,
    migrated_session_factory: async_sessionmaker[AsyncSession],
    corrupt_input: bool,
) -> None:
    repository = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)
    normalized = _payload(stored_draft)
    # This reset produced schema 1, which the next migration turns into today's payloads.
    spec_migration = runpy.run_path(
        "squid/core/persistence/migrations/versions/2026_12_06_0500-e7c2a9d41f36_submission_payloads_carry_specs.py"
    )
    current = spec_migration["_restore"](encode_submission(normalized))
    current["taxonomy"] = current.pop("tags")
    legacy = copy.deepcopy(current)
    legacy.update(payload_schema=2, creators=["Builder"])
    legacy.pop("credits")
    legacy.pop("links")
    legacy["details"] = {"kind": "general"}
    tags = legacy["taxonomy"]
    assert isinstance(tags, dict)
    tags.pop("restriction_proposal_fields")
    job = await transact(
        repository,
        lambda uow: uow.finalization_jobs.enqueue(
            stored_draft,
            normalized,
            actor_account_id=stored_draft.snapshot.owner_account_id,
            now=NOW,
            expires_at=NOW.add(hours=1),
        ),
        commit=True,
    )
    async with migrated_session_factory.begin() as session:
        # Seed the historical payload, then restore the immutable-input trigger before migrating it.
        await session.execute(
            text("ALTER TABLE submission_finalization_inputs DISABLE TRIGGER submission_finalization_inputs_immutable")
        )
        await session.execute(
            update(SubmissionFinalizationJob)
            .where(SubmissionFinalizationJob.id == job.job_id)
            .values(payload=legacy, payload_sha256=submission_payload_digest(legacy))
        )
        await session.execute(
            update(SubmissionFinalizationInput)
            .where(SubmissionFinalizationInput.job_id == job.job_id)
            .values(payload=legacy, payload_sha256="0" * 64 if corrupt_input else submission_payload_digest(legacy))
        )

        await session.execute(
            text("ALTER TABLE submission_finalization_inputs ENABLE TRIGGER submission_finalization_inputs_immutable")
        )

    migration = runpy.run_path(
        "squid/core/persistence/migrations/versions/2026_11_17_1900-b8e2c6f0a4d9_reset_finalization_payload_schema.py"
    )

    def apply(session: Session, operation: str) -> None:
        with Operations.context(MigrationContext.configure(session.connection())):
            migration[operation]()

    if corrupt_input:
        with pytest.raises(RuntimeError, match="conflicting digest"):
            async with migrated_session_factory.begin() as session:
                await session.run_sync(apply, "upgrade")
    else:
        async with migrated_session_factory.begin() as session:
            await session.run_sync(apply, "upgrade")

    async with migrated_session_factory() as session:
        retained = await session.get(SubmissionFinalizationJob, job.job_id)
        original = await session.get(SubmissionFinalizationInput, job.job_id)
        assert retained is not None
        assert original is not None
        if corrupt_input:
            assert retained.payload == legacy
            assert retained.payload_sha256 == submission_payload_digest(legacy)
        else:
            assert retained.payload == original.payload == current
            assert retained.payload_sha256 == original.payload_sha256 == submission_payload_digest(current)
            assert decode_submission(spec_migration["_rewrite"](original.payload)) == normalized

    if not corrupt_input:
        async with migrated_session_factory.begin() as session:
            await session.run_sync(apply, "downgrade")
        async with migrated_session_factory() as session:
            for model in (SubmissionFinalizationJob, SubmissionFinalizationInput):
                row = (await session.execute(select(model.payload, model.payload_sha256))).one()
                assert row.payload["payload_schema"] == 8
                assert row.payload_sha256 == submission_payload_digest(row.payload)
        async with migrated_session_factory.begin() as session:
            await session.run_sync(apply, "upgrade")
        async with migrated_session_factory() as session:
            for model in (SubmissionFinalizationJob, SubmissionFinalizationInput):
                row = (await session.execute(select(model.payload, model.payload_sha256))).one()
                assert row.payload == current
                assert row.payload_sha256 == submission_payload_digest(current)
