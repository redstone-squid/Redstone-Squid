"""Original uploads survive durable analysis and become build attachments atomically."""

import base64
import hashlib
from dataclasses import replace
from functools import partial
from pathlib import Path

import anyio
import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from whenever import Instant

from squid.bootstrap.schematics import SchematicResources, create_schematic_service
from squid.bootstrap.unit_of_work import SqlAlchemyUnitOfWork
from squid.config import SchematicConfig
from squid.core.actors import UserActor, WorkerActor
from squid.core.artifacts.infrastructure import LocalArtifactStore
from squid.core.builds.domain import BuildStatus
from squid.core.builds.form import CheckedInFormManifestRegistry
from squid.core.builds.models import Build
from squid.core.permissions.application import PermissionService
from squid.core.schematics.application import IngestedSchematic, IngestRequest
from squid.core.schematics.application.duplicates import ALL_BUILDS, DuplicateCandidate, DuplicateScope
from squid.core.schematics.application.jobs import SchematicJobService
from squid.core.schematics.application.storage import SchematicStorageService
from squid.core.schematics.errors import InvalidSchematicError
from squid.core.schematics.infrastructure.durable import SchematicJobRunner
from squid.core.schematics.infrastructure.worker import SchematicWorkerPool
from squid.core.schematics.models import BuildSchematic, SchematicRenderQueueItem
from squid.core.submissions.application import SubmissionDraftService
from squid.core.submissions.application.commit import BuildSubmissionExecutor
from squid.core.submissions.application.finalization import ClaimedFinalizationJob
from squid.core.submissions.application.schematics import DraftSchematicService
from squid.core.submissions.domain import DraftStatus
from squid.core.submissions.domain.finalization import (
    FinalizedBuild,
    SchematicArtifactState,
    SchematicRightsPolicy,
    SubmissionSchematicLicense,
    SubmissionSchematicVisibility,
)
from squid.core.submissions.domain.schematics import DraftSchematicState
from squid.core.submissions.infrastructure.finalization_repository import PostgresFinalizationJobRepository
from squid.core.submissions.models.entities import SubmissionDraft
from squid.core.submissions.models.schematics import DraftSchematicSource
from squid.core.versions.application.services import VersionService
from tests.integration.submissions.test_commit import PreparedBuilds
from tests.integration.submissions.test_schematics import create_draft, reload
from tests.support.build_edits import build_edit_session
from tests.support.database import TEST_WORKER
from tests.support.submission_targets import claim_submission, normalized_submission, seed_account_and_version
from tests.support.unit_of_work import transact
from tests.unit.schematics.fakes import make_analysis


@pytest.mark.schematic
@pytest.mark.parametrize("public", [False, True])
async def test_original_upload_reaches_build_and_preview_queue(
    migrated_session_factory: async_sessionmaker[AsyncSession],
    tmp_path: Path,
    public: bool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    native = pytest.importorskip("nucleation")
    schematic = native.Schematic.create("original contents")
    schematic.set_block(0, 0, 0, "minecraft:stone")
    data = base64.b64decode(schematic.to_schematic_b64())
    sessions = migrated_session_factory
    uows = partial(SqlAlchemyUnitOfWork, sessions, TEST_WORKER)
    owner = await seed_account_and_version(sessions)
    draft = await create_draft(sessions, owner)
    artifacts = LocalArtifactStore(tmp_path / "objects")
    jobs = SchematicJobService(uow_factory=uows, actor=TEST_WORKER.effective)
    config = SchematicConfig(job_poll_interval_seconds=0.01, job_wait_timeout_seconds=10)
    schematics = create_schematic_service(
        config,
        artifacts,
        jobs,
        SchematicResources.create(config),
        versions=VersionService(uow_factory=uows, actor=TEST_WORKER.effective),
        uow_factory=uows,
        permissions=PermissionService(uow_factory=uows),
        actor=TEST_WORKER.effective,
    )
    drafts = SubmissionDraftService(CheckedInFormManifestRegistry(), uow_factory=uows, actor=TEST_WORKER.effective)
    uploads = partial(DraftSchematicService, drafts, artifacts, uow_factory=uows, ingestor=schematics)
    source = await uploads(actor=UserActor(account_id=owner)).upload(
        draft.snapshot.id, filename="original.schem", data=data
    )
    assert source.state is DraftSchematicState.PENDING
    assert (
        await uploads(actor=UserActor(account_id=owner)).read_for_draft(draft.snapshot.id)
    ).state is SchematicArtifactState.PROCESSING

    # A fresh service instance processes the retained work after the uploader goes away.
    uploads = partial(DraftSchematicService, drafts, artifacts, uow_factory=uows, ingestor=schematics)
    async with SchematicWorkerPool(config).running() as analyzer:
        runner = SchematicJobRunner(jobs, artifacts, analyzer, config, actor=WorkerActor(worker_name="test-worker"))

        async def pump() -> None:
            while True:
                await runner.process_batch()
                await anyio.sleep(0.01)

        with anyio.fail_after(20):
            async with anyio.create_task_group() as tasks:
                tasks.start_soon(pump)
                await uploads(actor=WorkerActor(worker_name="test-worker")).process_pending()
                tasks.cancel_scope.cancel()
    ready = await uploads(actor=UserActor(account_id=owner)).read_for_draft(draft.snapshot.id)
    assert ready.artifact_id == source.id
    assert ready.state is SchematicArtifactState.READY
    assert await artifacts.get(source.object_key, max_bytes=len(data)) == data
    assert (
        await SchematicStorageService(artifacts, uow_factory=uows, actor=TEST_WORKER.effective).get_file(
            source.sha256 or ""
        )
        == data
    )
    # Replaying the same upload must preserve completed analysis.
    assert (
        await uploads(actor=UserActor(account_id=owner)).upload(
            draft.snapshot.id, filename=source.filename, data=data, upload_id=source.id
        )
    ).state is DraftSchematicState.READY

    payload = normalized_submission(owner, draft.snapshot.id, "Java 1.21.0")
    payload = replace(payload, artifacts=replace(payload.artifacts, schematic_id=source.id))
    if public:
        payload = replace(
            payload,
            schematic_policy=SchematicRightsPolicy(
                SubmissionSchematicVisibility.PUBLIC_DOWNLOAD,
                SubmissionSchematicLicense.CC_BY_4_0,
                rights_attested=True,
            ),
        )
    current = await reload(sessions, draft)
    now = Instant.now()
    await transact(
        uows,
        lambda uow: uow.finalization_jobs.enqueue(
            current, payload, actor_account_id=current.snapshot.owner_account_id, now=now, expires_at=current.expires_at
        ),
        commit=True,
    )
    claim = await claim_submission(uows, now=now)
    executor = BuildSubmissionExecutor(
        PreparedBuilds(), uow_factory=uows, actor=WorkerActor(worker_name="submission-finalization")
    )

    async def fail_receipt(
        self: PostgresFinalizationJobRepository, job: ClaimedFinalizationJob, result: FinalizedBuild, *, now: Instant
    ) -> bool:
        raise RuntimeError("receipt write failed")

    with monkeypatch.context() as patch:
        patch.setattr(PostgresFinalizationJobRepository, "complete", fail_receipt)
        with pytest.raises(RuntimeError, match="receipt write failed"):
            await executor.execute(claim, now=now)
    async with sessions() as session:
        assert (await session.scalars(select(BuildSchematic))).all() == []
        assert (await session.scalars(select(SchematicRenderQueueItem))).all() == []
    result = await executor.execute(claim, now=now)
    assert result is not None
    async with sessions() as session:
        attachment = (await session.scalars(select(BuildSchematic))).one()
        assert attachment.file_sha256 == source.sha256
        assert attachment.original_filename == "original.schem"
        assert attachment.uploaded_by_account_id == owner
        assert attachment.is_primary
        assert attachment.visibility == payload.schematic_policy.visibility.value
        assert (attachment.rights_attested_at is not None) is public
        assert (attachment.published_at is not None) is public
        assert (await session.scalars(select(SchematicRenderQueueItem.build_id))).all() == [attachment.build_id]
    # Replayed claims cannot create duplicate attachments or receipts.
    assert await executor.execute(claim, now=now) is None
    # The same file is now recognized as a duplicate of the build it created.
    worker = uploads(actor=WorkerActor(worker_name="test-worker"))
    assert [(match["build_id"], match["tier"]) for match in await worker.duplicates(draft.snapshot.id)] == [
        (attachment.build_id, "identical")
    ]
    async with build_edit_session(sessions) as session:
        build = await session.get_one(Build, attachment.build_id)
        build.submission_status = BuildStatus.APPROVED
    # Submitters only hear of builds whose file they could open.
    seen = await uploads(actor=UserActor(account_id=owner)).lookalikes(draft.snapshot.id, source.id)
    assert [match.build_id for match in seen] == ([attachment.build_id] if public else [])


class ControlledIngestor:
    """Fail one source while allowing other durable work to progress."""

    def __init__(self, failure: Exception | None) -> None:
        self.failure = failure
        self.calls = 0

    async def ingest(self, request: IngestRequest) -> IngestedSchematic:
        self.calls += 1
        if self.failure is not None:
            raise self.failure
        digest = hashlib.sha256(request.data).hexdigest()
        return IngestedSchematic(digest, make_analysis(sha256=digest))

    async def find_duplicates(
        self, ingested: IngestedSchematic, *, scope: DuplicateScope = ALL_BUILDS
    ) -> list[DuplicateCandidate]:
        return []


@pytest.mark.parametrize("invalid", [False, True])
async def test_processing_rejects_invalid_files_but_retries_infrastructure_failures(
    migrated_session_factory: async_sessionmaker[AsyncSession], tmp_path: Path, invalid: bool
) -> None:
    sessions = migrated_session_factory
    uows = partial(SqlAlchemyUnitOfWork, sessions, TEST_WORKER)
    owner = await seed_account_and_version(sessions)
    draft = await create_draft(sessions, owner)
    artifacts = LocalArtifactStore(tmp_path)
    drafts = SubmissionDraftService(CheckedInFormManifestRegistry(), uow_factory=uows, actor=TEST_WORKER.effective)
    failure = InvalidSchematicError("Invalid NBT") if invalid else RuntimeError("storage temporarily unavailable")
    ingestor = ControlledIngestor(failure)
    uploads = partial(DraftSchematicService, drafts, artifacts, uow_factory=uows, ingestor=ingestor)
    source = await uploads(actor=UserActor(account_id=owner)).upload(
        draft.snapshot.id, filename="source.schem", data=b"original bytes"
    )
    await uploads(actor=WorkerActor(worker_name="test-worker")).process_pending()
    state = (await uploads(actor=UserActor(account_id=owner)).list(draft.snapshot.id))[0].state
    assert state is (DraftSchematicState.REJECTED if invalid else DraftSchematicState.PENDING)
    async with sessions() as session:
        stored = await session.get(DraftSchematicSource, source.id)
        assert stored is not None
        assert stored.last_error
    ingestor.failure = None
    await uploads(actor=WorkerActor(worker_name="test-worker")).process_pending()
    assert ingestor.calls == (1 if invalid else 2)
    ready = await uploads(actor=UserActor(account_id=owner)).read_for_draft(draft.snapshot.id)
    assert ready.state is (SchematicArtifactState.REJECTED if invalid else SchematicArtifactState.READY)


async def test_late_analysis_cannot_resurrect_a_deleted_source(
    migrated_session_factory: async_sessionmaker[AsyncSession], tmp_path: Path
) -> None:
    sessions = migrated_session_factory
    uows = partial(SqlAlchemyUnitOfWork, sessions, TEST_WORKER)
    owner = await seed_account_and_version(sessions)
    draft = await create_draft(sessions, owner)
    artifacts = LocalArtifactStore(tmp_path)
    drafts = SubmissionDraftService(CheckedInFormManifestRegistry(), uow_factory=uows, actor=TEST_WORKER.effective)
    uploads = partial(DraftSchematicService, drafts, artifacts, uow_factory=uows)
    source = await uploads(actor=UserActor(account_id=owner)).upload(
        draft.snapshot.id, filename="source.schem", data=b"original bytes"
    )
    await uploads(actor=UserActor(account_id=owner)).discard(draft.snapshot.id, source.id)
    # Open drafts keep files they have removed, so undo can restore them.
    async with sessions.begin() as session:
        await session.execute(update(SubmissionDraft).values(status=DraftStatus.EXPIRED))
        await session.execute(update(DraftSchematicSource).values(updated_at=Instant.now().subtract(minutes=10)))
    await uploads(actor=WorkerActor(worker_name="test-worker")).cleanup()
    source_sha256 = source.sha256
    assert source_sha256 is not None
    await transact(
        uows,
        lambda uow: uow.draft_schematics.finish_analysis(
            source, IngestedSchematic(source_sha256, make_analysis(sha256=source_sha256))
        ),
        commit=True,
    )
    async with sessions() as session:
        stored = await session.get(DraftSchematicSource, source.id)
        assert stored is not None
        assert stored.state is DraftSchematicState.DELETED
        assert stored.analysis is None
