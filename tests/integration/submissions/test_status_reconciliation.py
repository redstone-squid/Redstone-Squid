"""Inference runs and draft changes enqueue Discord status updates.

The public status includes progress and source message IDs, but omits the original
message content used for inference.
"""

from dataclasses import replace
from functools import partial
from uuid import uuid4

from pydantic import TypeAdapter
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from squid.bootstrap.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.builds.application.inference import BuildInferenceInput, InferredSpec
from squid.core.builds.domain import BuildSpec
from squid.core.builds.domain.models import BuildKind
from squid.core.errors import JSONValue
from squid.core.submissions.application.inference_runs import candidate_id
from squid.core.submissions.domain import DraftStatus
from squid.core.submissions.models.entities import SubmissionDraft
from squid.core.sync.models import DiscordSyncQueueItem
from tests.integration.submissions.test_schematics import create_draft
from tests.support.database import TEST_WORKER
from tests.support.submission_targets import seed_account_and_version
from tests.support.unit_of_work import transact


async def test_run_and_draft_changes_enqueue_minimal_status(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    sessions = migrated_session_factory
    owner = await seed_account_and_version(sessions)
    run = uuid4()
    bundle = BuildInferenceInput.from_single_message(
        author_name="owner",
        content="private original facts",
        message_id=123,
        author_id=456,
        channel_id=789,
        server_id=987,
    )
    inputs: dict[str, JSONValue] = {
        "purpose": "submission",
        "bundle": TypeAdapter(BuildInferenceInput).dump_python(bundle, mode="json"),
    }
    runs = partial(SqlAlchemyUnitOfWork, sessions, TEST_WORKER)
    claim = await transact(runs, lambda uow: uow.inference_runs.begin(run, owner, inputs, capacity=1000), commit=True)
    claim_token = claim.token
    assert claim_token is not None
    await transact(
        runs,
        lambda uow: uow.inference_runs.complete(
            run, claim_token, (InferredSpec(BuildSpec(category=BuildKind.OTHER), ()),)
        ),
        commit=True,
    )
    initial = await create_draft(sessions, owner)
    draft = replace(initial, snapshot=replace(initial.snapshot, id=candidate_id(run, 0)), inference_run_id=run)
    await transact(
        partial(SqlAlchemyUnitOfWork, sessions, TEST_WORKER),
        lambda uow: uow.submission_drafts.create(draft),
        commit=True,
    )
    async with sessions.begin() as session:
        row = await session.get(SubmissionDraft, draft.snapshot.id)
        assert row is not None
        row.status = DraftStatus.NEEDS_ATTENTION
    status = await transact(runs, lambda uow: uow.inference_runs.public_status(run))
    assert status is not None
    assert status.candidates == ("needs attention",)
    assert status.source_message_id == 123
    assert "private original facts" not in repr(status)
    async with sessions() as session:
        kinds = set(
            await session.scalars(
                select(DiscordSyncQueueItem.resource_kind).where(
                    DiscordSyncQueueItem.source_key.in_((str(run), str(draft.snapshot.id)))
                )
            )
        )
    assert kinds == {"inference_run", "submission_draft"}
