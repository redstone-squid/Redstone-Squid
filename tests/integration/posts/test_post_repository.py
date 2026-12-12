"""Post persistence, replacement, and render tracking."""

from functools import partial

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from squid.bootstrap.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.errors import InvalidStateError
from squid.core.messages.application.services import MessageService
from squid.core.messages.domain import MessageSnapshot
from squid.core.posts.application.services import PostService
from tests.support.database import TEST_WORKER

CHANNEL = 5000
OTHER_CHANNEL = 5001


async def _seed_guild(session_factory: async_sessionmaker[AsyncSession]) -> None:
    async with session_factory.begin() as session:
        await session.execute(text("INSERT INTO server_settings (server_id) VALUES (4000)"))


async def _observe(session_factory: async_sessionmaker[AsyncSession], *message_ids: int) -> None:
    """Record the message snapshots the posts will point at."""
    messages = MessageService(uow_factory=partial(SqlAlchemyUnitOfWork, session_factory, TEST_WORKER))
    for message_id in message_ids:
        await messages.observe(
            MessageSnapshot(id=message_id, channel_id=CHANNEL, author_id=7000, guild_id=4000, content=None)
        )


async def test_one_live_post_per_resource_and_channel(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await _seed_guild(migrated_session_factory)
    await _observe(migrated_session_factory, 100, 101)
    posts = PostService(uow_factory=partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER))

    await posts.record(
        message_id=100,
        channel_id=CHANNEL,
        resource_kind="build",
        resource_key="42",
        surface="build_card",
        applied_revision=1,
    )

    with pytest.raises(IntegrityError):
        await posts.record(
            message_id=101,
            channel_id=CHANNEL,
            resource_kind="build",
            resource_key="42",
            surface="build_card",
            applied_revision=1,
        )


async def test_applied_revision_never_moves_backwards(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await _seed_guild(migrated_session_factory)
    await _observe(migrated_session_factory, 100)
    posts = PostService(uow_factory=partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER))
    await posts.record(
        message_id=100,
        channel_id=CHANNEL,
        resource_kind="build",
        resource_key="42",
        surface="build_card",
        applied_revision=1,
    )

    await posts.mark_applied("build", "42", 9)
    await posts.mark_applied("build", "42", 4)

    assert (await posts.list_for_resource("build", "42"))[0].applied_revision == 9


async def test_a_send_retains_its_marker_until_its_message_and_post_are_committed(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await _seed_guild(migrated_session_factory)
    posts = PostService(uow_factory=partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER))
    send = await posts.start_send(
        resource_kind="build", resource_key="42", channel_id=CHANNEL, surface="build_card", generation=1
    )
    retry = await posts.start_send(
        resource_kind="build", resource_key="42", channel_id=CHANNEL, surface="build_card", generation=2
    )
    assert send.id == retry.id
    assert retry.generation == 2
    assert len(await posts.unfinished_sends("build", "42")) == 1
    await posts.finish_send(
        retry, MessageSnapshot(id=101, channel_id=CHANNEL, author_id=7000, guild_id=4000, content=None)
    )
    assert await posts.unfinished_sends("build", "42") == []
    (card,) = await posts.list_for_resource("build", "42")
    assert (card.message_id, card.applied_revision) == (101, 2)


async def test_post_updates_and_deletion_roll_back_together(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await _seed_guild(migrated_session_factory)
    await _observe(migrated_session_factory, 100, 101)
    factory = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)
    posts = PostService(uow_factory=factory)
    for message_id, channel_id in ((100, CHANNEL), (101, OTHER_CHANNEL)):
        await posts.record(
            message_id=message_id,
            channel_id=channel_id,
            resource_kind="build",
            resource_key="42",
            surface="build_card",
            applied_revision=1,
        )

    async with factory() as uow:
        repository = uow.posts
        loaded = await repository.list_for_resource("build", "42")
        await repository.mark_applied("build", "42", 9)
        await repository.mark_rendered(100, 4)
        assert loaded[0].applied_revision == 9
        assert await repository.suppress(100)
        assert not loaded[0].is_live
        await repository.forget(101)
        assert len(await repository.list_for_resource("build", "42")) == 1

    stored = await posts.list_for_resource("build", "42")
    assert len(stored) == 2
    assert all(post.applied_revision == 1 and post.is_live for post in stored)
    with pytest.raises(InvalidStateError):
        await repository.forget(100)

    await posts.forget(100)
    assert await posts.resolve(100) is None
    assert await posts.resolve(101) is not None
