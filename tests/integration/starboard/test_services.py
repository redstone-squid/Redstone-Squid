"""Starboard transaction and tracked-setting behavior on the deployed schema."""

from functools import partial

import pytest
from anyio import create_task_group
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from whenever import Instant

from squid.bootstrap.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.actors import AnonymousActor, UserActor
from squid.core.errors import InvalidStateError
from squid.core.messages.models import Message
from squid.core.starboard.application import PendingVote, StarboardService
from squid.core.starboard.models import OriginMessage
from tests.support.database import TEST_WORKER
from tests.support.starboard_setup import create_starboard


async def test_concurrent_votes_commit_and_abandoned_votes_leave_no_entry(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    factory = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)
    async with factory() as uow:
        await uow.settings.get_or_create_for_update(10)
        await uow.commit()
    service = StarboardService(uow_factory=factory, actor=AnonymousActor())
    config = await create_starboard(factory, 10, 20, required=1.0)
    origin = OriginMessage(
        id=100,
        author_is_bot=False,
        message=Message(
            id=100, guild_id=10, channel_id=30, author_id=40, created_at=Instant.now().subtract(seconds=60)
        ),
    )
    async with factory() as uow:
        repository = uow.starboards
        await repository.record_votes(origin, 50, [PendingVote(config, "⭐", "up", 1.0)])
        assert await uow.starboards.entry_state(config.id, origin.id) is not None
    assert await service.entry_state(config.id, origin.id) is None
    with pytest.raises(InvalidStateError):
        await repository.record_votes(origin, 50, ())

    async with create_task_group() as tasks:
        tasks.start_soon(
            partial(
                StarboardService(uow_factory=factory, actor=UserActor(discord_user_id=50, guild_id=10)).record_vote,
                channels=(30,),
            ),
            origin,
            "⭐",
        )
        tasks.start_soon(
            partial(
                StarboardService(uow_factory=factory, actor=UserActor(discord_user_id=51, guild_id=10)).record_vote,
                channels=(30,),
            ),
            origin,
            "⭐",
        )
    stored = await service.entry_state(config.id, origin.id)
    assert stored is not None
    assert stored.entry.score == 2.0
    assert stored.entry.raw_count == 2


async def test_shared_deletion_survives_reactions_and_recounts(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    factory = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)
    service = StarboardService(uow_factory=factory, actor=AnonymousActor())
    config = await create_starboard(factory, 10, 20, required=1.0)
    origin = OriginMessage(
        id=100,
        author_is_bot=False,
        message=Message(
            id=100, guild_id=10, channel_id=30, author_id=40, created_at=Instant.now().subtract(seconds=60)
        ),
    )
    vote = PendingVote(config, "⭐", "up", 1.0)
    async with factory() as uow:
        await uow.starboards.record_votes(origin, 50, [vote])
        await uow.commit()
    deleted_at = Instant.from_utc(2026, 11, 9)
    async with migrated_session_factory.begin() as session:
        await session.execute(text("UPDATE messages SET content = 'retained' WHERE id = 100"))
        await session.execute(text("DELETE FROM discord_sync_queue"))
    async with factory() as uow:
        # This is the shared message handler's path, without a starboard-specific deletion call.
        await uow.messages.mark_deleted((origin.id,), deleted_at)
        await uow.commit()
    async with migrated_session_factory() as session:
        assert (
            await session.scalar(
                text("SELECT count(*) FROM discord_sync_queue WHERE resource_kind = 'starboard_entry'")
            )
            == 1
        )
    worker = StarboardService(uow_factory=factory, actor=TEST_WORKER.effective)
    assert await worker.mark_origins_deleted([999, origin.id]) == ((config.id, origin.id),)
    for recount in (False, True):
        async with factory() as uow:
            if recount:
                await uow.starboards.recount_votes(origin, [(50, vote)])
            else:
                await uow.starboards.record_votes(origin, 50, [vote])
            await uow.commit()
        state = await service.entry_state(config.id, origin.id)
        assert state is not None
        assert not state.origin.present
        assert state.origin.deleted_at == deleted_at
        assert state.origin.message.content == "retained"
    async with factory() as uow:
        before = await uow.starboards.entry_state(config.id, origin.id)
        assert before is not None
        assert not before.origin.has_image
        origin.has_image = True
        await uow.starboards.recount_votes(origin, [(50, vote)])
        after = await uow.starboards.entry_state(config.id, origin.id)
        assert after is not None
        assert after.origin.has_image
        assert not after.origin.present
        await uow.commit()
