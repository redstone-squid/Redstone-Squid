"""Vote replacement and source matching using the starboard ORM tables without migration triggers."""

from collections.abc import AsyncGenerator

import pytest
from sqlalchemy import insert
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker
from whenever import Instant

from squid.bootstrap.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.messages.models import Message
from squid.core.settings.models import ServerSetting
from squid.core.starboard.application import PendingVote
from squid.core.starboard.models import (
    OriginMessage,
    StarboardConfig,
    StarboardEmoji,
    StarboardEntry,
    StarboardRoleMultiplier,
    StarboardSource,
    StarboardVote,
)
from squid.core.starboard.models import (
    StarboardEmoji as StarboardEmojiRow,
)
from tests.support.database import TEST_WORKER
from tests.support.schema import model_tables

TABLES = model_tables(
    ServerSetting,
    Message,
    StarboardConfig,
    StarboardEmojiRow,
    StarboardSource,
    OriginMessage,
    StarboardVote,
    StarboardEntry,
    StarboardRoleMultiplier,
)


@pytest.fixture(autouse=True)
async def starboard_schema(async_engine: AsyncEngine) -> AsyncGenerator[None]:
    async with async_engine.begin() as connection:
        for table in TABLES:
            await connection.run_sync(table.create)
    try:
        yield
    finally:
        async with async_engine.begin() as connection:
            for table in reversed(TABLES):
                await connection.run_sync(table.drop)


async def seed_guild(
    async_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with async_session_factory.begin() as session:
        await session.execute(insert(ServerSetting).values(server_id=10))


async def test_vote_overwrite_and_exact_emoji_withdrawal(
    async_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await seed_guild(async_session_factory)
    async with SqlAlchemyUnitOfWork(async_session_factory, TEST_WORKER) as uow:
        created = await uow.starboards.create(
            StarboardConfig(
                id=0,
                guild_id=10,
                channel_id=20,
                name="main",
                emojis=(StarboardEmoji(emoji="⭐", direction="up"), StarboardEmoji(emoji="💩", direction="down")),
                required=1,
            )
        )
        await uow.commit()
    origin = OriginMessage(
        id=100,
        author_is_bot=False,
        message=Message(id=100, guild_id=10, channel_id=30, author_id=40, created_at=Instant.now()),
    )

    async with SqlAlchemyUnitOfWork(async_session_factory, TEST_WORKER) as uow:
        keys = await uow.starboards.record_votes(origin, 50, (PendingVote(created, "⭐", "up", 1),))
        await uow.commit()
    assert keys == [(created.id, origin.id)]
    async with SqlAlchemyUnitOfWork(async_session_factory, TEST_WORKER) as uow:
        state = await uow.starboards.entry_state(created.id, origin.id)
    assert state is not None
    assert state.entry.score == 1

    async with SqlAlchemyUnitOfWork(async_session_factory, TEST_WORKER) as uow:
        await uow.starboards.record_votes(origin, 50, (PendingVote(created, "💩", "down", 1),))
        await uow.commit()
    async with SqlAlchemyUnitOfWork(async_session_factory, TEST_WORKER) as uow:
        state = await uow.starboards.entry_state(created.id, origin.id)
    assert state is not None
    assert state.entry.score == -1

    # Withdrawing an emoji the member did not cast changes nothing.
    async with SqlAlchemyUnitOfWork(async_session_factory, TEST_WORKER) as uow:
        assert await uow.starboards.withdraw_vote(origin.id, 50, "⭐") == ()
        await uow.commit()

    async with SqlAlchemyUnitOfWork(async_session_factory, TEST_WORKER) as uow:
        await uow.starboards.withdraw_vote(origin.id, 50, "💩")
        await uow.commit()
    async with SqlAlchemyUnitOfWork(async_session_factory, TEST_WORKER) as uow:
        state = await uow.starboards.entry_state(created.id, origin.id)
    assert state is not None
    assert state.entry.score == 0
    assert state.entry.raw_count == 0


async def test_a_board_reads_every_channel_or_only_the_ones_it_names(
    async_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await seed_guild(async_session_factory)
    async with SqlAlchemyUnitOfWork(async_session_factory, TEST_WORKER) as uow:
        everywhere = await uow.starboards.create(StarboardConfig(id=0, guild_id=10, channel_id=20, name="all"))
        named = await uow.starboards.create(
            StarboardConfig(id=0, guild_id=10, channel_id=20, name="named", sources=(30, 31))
        )
        await uow.commit()

    async with SqlAlchemyUnitOfWork(async_session_factory, TEST_WORKER) as uow:
        assert (everywhere.sources, named.sources) == (None, (30, 31))
        # A thread is read through its own ID or its parent's.
        assert [board.id for board in await uow.starboards.configs_for_source(10, (99, 30))] == [
            everywhere.id,
            named.id,
        ]
        assert [board.id for board in await uow.starboards.configs_for_source(10, (99,))] == [everywhere.id]
        # Forgetting the last named channel must not widen the board to every channel.
        await uow.starboards.forget_channels(10, {30, 31})
        assert [board.sources for board in await uow.starboards.list_for_guild(10)] == [None, ()]


async def test_forgetting_a_deleted_channel_disables_its_board_and_drops_it_as_a_source(
    async_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    # "first" posts to channel 20 and also reads from channel 30; "second" posts to channel 21.
    # Guild 10 has no settings row yet: creating a board makes one.
    async with SqlAlchemyUnitOfWork(async_session_factory, TEST_WORKER) as uow:
        first = await uow.starboards.create(StarboardConfig(id=0, guild_id=10, channel_id=20, name="first", required=1))
        await uow.starboards.create(StarboardConfig(id=0, guild_id=10, channel_id=21, name="second", required=1))
        await uow.commit()
    async with async_session_factory.begin() as session:
        await session.execute(insert(StarboardSource).values(starboard_id=first.id, guild_id=10, channel_id=30))

    async with SqlAlchemyUnitOfWork(async_session_factory, TEST_WORKER) as uow:
        assert await uow.starboards.referenced_channels(10) == {20, 21, 30}
        assert await uow.starboards.forget_channels(10, {20, 30})
        await uow.commit()

    async with SqlAlchemyUnitOfWork(async_session_factory, TEST_WORKER) as uow:
        boards = {board.name: board for board in await uow.starboards.list_for_guild(10)}
        # The disabled board's destination is no longer listed, so it is not checked again.
        assert await uow.starboards.referenced_channels(10) == {21}
        assert not await uow.starboards.forget_channels(10, {20, 30})
    assert (boards["first"].enabled, boards["second"].enabled) == (False, True)
