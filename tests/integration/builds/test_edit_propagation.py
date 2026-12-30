"""Approved door edits converge across record results, search, and Discord cards."""

import os
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack
from dataclasses import replace
from unittest.mock import Mock

import discord
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from squid.bootstrap import Infrastructure
from squid.bot.posts.renderers import BuildCardRenderer
from squid.bot.utils.web import MediaPreviewClient
from squid.config import WorkerProcessConfig
from squid.core.actors import ActingContext, UserActor
from squid.core.builds.domain import BuildStatus, DoorSpec
from squid.core.builds.models import Door
from squid.core.permissions.domain.catalogue import BUILD_SUBMISSION_EDIT
from squid.core.permissions.models import PermissionGrant
from squid.core.persistence.engine import DatabaseEngine
from squid.core.records.application.read_models import RecordListFilters
from squid.core.records.domain import RecordCriterion
from squid.core.search.application.projection import refresh_search_index
from squid.core.search.application.results import RecordDocumentKey
from squid.core.search.models import SearchDocument, SearchDocumentContent, SearchValue
from squid.core.settings.models import ServerSetting
from squid.core.sync.application import DiscordReconciliationService, ReconciliationAction, ReconciliationResource
from squid.core.voting.domain import VoteKind, VoteSessionResult, VoteStatus
from squid.core.voting.models import BuildVoteSession, VoteSession
from tests.support.build_edits import build_edit_session
from tests.support.database import TEST_WORKER
from tests.support.discord import make_layout_bot
from tests.support.services import bot_application
from tests.support.submission_targets import seed_account_and_version


@pytest.fixture
async def infrastructure(migrated_session_factory: async_sessionmaker[AsyncSession]) -> AsyncIterator[Infrastructure]:
    config = WorkerProcessConfig.from_values(
        {"database": {"url": os.environ["SQUID_DATABASE_URL"]}, "verification": {"code_pepper": "test"}}
    ).runtime
    async with AsyncExitStack() as resources:
        db = DatabaseEngine(config.database)
        resources.push_async_callback(db.close)
        yield Infrastructure(db, config, resources)


async def test_two_timing_corrections_promote_an_unedited_door(
    migrated_session_factory: async_sessionmaker[AsyncSession],
    infrastructure: Infrastructure,
) -> None:
    sessions = migrated_session_factory
    account_id = await seed_account_and_version(sessions)
    async with build_edit_session(sessions) as session:
        doors = [
            Door(
                submitter_account_id=account_id,
                submission_status=BuildStatus.APPROVED,
                orientation="Door",
                door_width=2,
                door_height=2,
                width=4,
                height=4,
                depth=4,
                normal_opening_time=ticks,
            )
            for ticks in (20, 10)
        ]
        session.add_all(doors)
        session.add(ServerSetting(server_id=700, builds_channel_id=800))
        session.add(PermissionGrant(pattern=BUILD_SUBMISSION_EDIT.name, effect=1, subject_account_id=account_id))
        review = VoteSession(
            kind=VoteKind.BUILD,
            status=VoteStatus.CLOSED,
            result=VoteSessionResult.APPROVED,
            author_account_id=account_id,
            pass_threshold=3,
            fail_threshold=-3,
            quorum=1,
        )
        session.add(review)
        await session.flush()
        challenger, incumbent = (door.id for door in doors)
        session.add(BuildVoteSession(vote_session_id=review.id, build_id=incumbent, changes=[]))

    worker = infrastructure.open(TEST_WORKER)
    factory = worker.uow_factory
    records = worker.records.computation
    reconciliation = DiscordReconciliationService(uow_factory=factory)
    filters = RecordListFilters(criteria=(RecordCriterion.FASTEST,))

    async def published_fastest() -> tuple[int, tuple[int, ...]]:
        async with factory() as uow:
            (result,) = [
                listed.record
                for listed in (await uow.record_queries.list_published_records(filters=filters, page_size=20)).items
            ]
            return result.record_id, result.holder_build_ids

    indexed_time = (
        select(SearchValue.numeric_value)
        .join(SearchDocument, SearchDocument.id == SearchValue.document_id)
        .where(
            SearchDocument.resource_kind == "build",
            SearchDocument.source_key == str(incumbent),
            SearchValue.field_name == "opening_time",
        )
    )
    await records.process_queue()
    record_id, holders = await published_fastest()
    assert holders == (incumbent,)
    indexed_holders = (
        select(SearchDocumentContent.document_data["holder_build_ids"])
        .join(SearchDocument, SearchDocument.id == SearchDocumentContent.document_id)
        .where(SearchDocument.resource_kind == "record", SearchDocument.source_key == str(RecordDocumentKey(record_id)))
    )
    _, failed = await refresh_search_index(factory, actor=TEST_WORKER.effective)
    assert failed == 0
    async with sessions() as session:
        assert (await session.execute(indexed_time)).scalar_one() == 10
        assert (await session.execute(indexed_holders)).scalar_one() == [incumbent]
    for job in await reconciliation.claim():
        assert await reconciliation.complete(job)

    moderator = ActingContext.direct(UserActor(account_id=account_id))
    builds = infrastructure.open(moderator).builds
    edited = await builds.get(incumbent)
    assert edited is not None
    # The intermediate correction leaves this door fastest. Only the second transfers the title.
    for ticks in (15, 30):
        spec = edited.spec()
        assert isinstance(spec.details, DoorSpec)
        edited = await builds.apply_edit(
            incumbent,
            replace(spec, details=replace(spec.details, normal_opening_time=ticks)),
            expected_revision=edited.revision,
        )

    await records.process_queue()
    assert await published_fastest() == (record_id, (challenger,))
    _, failed = await refresh_search_index(factory, actor=TEST_WORKER.effective)
    assert failed == 0
    async with sessions() as session:
        assert (await session.execute(indexed_time)).scalar_one() == 30
        assert (await session.execute(indexed_holders)).scalar_one() == [challenger]

    jobs = await reconciliation.claim()
    assert sorted((job.resource_kind, job.source_key, job.action) for job in jobs) == [
        (ReconciliationResource.BUILD, str(incumbent), ReconciliationAction.REFRESH),
        (ReconciliationResource.VOTE_SESSION, str(review.id), ReconciliationAction.REFRESH),
    ]
    build_job = next(job for job in jobs if job.resource_kind is ReconciliationResource.BUILD)
    guild = Mock(spec=discord.Guild, id=700)
    channel = Mock(spec=discord.TextChannel, id=800, guild=guild)
    bot = make_layout_bot(
        guilds=[guild],
        get_channel={channel.id: channel}.get,
        application=bot_application(build_queries=worker.build_queries, settings=worker.settings),
        media_previews=MediaPreviewClient(),
    )
    posts = await BuildCardRenderer(bot).desired(build_job.source_key, set())
    assert posts is not None
    (post,) = posts
    assert (post.channel_id, post.surface) == (800, "build_card")
    assert post.payload.view is not None
    assert "30 gt" in str(post.payload.view.to_components())
