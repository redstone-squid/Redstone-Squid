import pytest
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from squid.bootstrap.unit_of_work import SqlAlchemyUnitOfWork
from squid.config import DatabaseConfig
from squid.core.actors import ActingContext, UserActor, current_acting_context
from squid.core.errors import DatabaseUnavailableError
from squid.core.persistence.engine import DatabaseEngine
from tests.support.database import TEST_WORKER


def _url(session_factory: async_sessionmaker[AsyncSession]) -> SecretStr:
    bind = session_factory.kw["bind"]
    assert isinstance(bind, AsyncEngine)
    return SecretStr(bind.url.render_as_string(hide_password=False))


async def test_an_exhausted_pool_fails_fast_as_database_unavailable(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    database = DatabaseEngine(
        DatabaseConfig(url=_url(migrated_session_factory), pool_size=1, pool_max_overflow=0, pool_timeout_seconds=0.1)
    )
    try:
        async with SqlAlchemyUnitOfWork(database.async_session, TEST_WORKER):
            with pytest.raises(DatabaseUnavailableError):
                await SqlAlchemyUnitOfWork(database.async_session, TEST_WORKER).__aenter__()
    finally:
        await database.close()


async def test_work_can_still_choose_its_isolation_level(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Entering checks out a connection but must not start the transaction's snapshot."""
    with current_acting_context.set(ActingContext.direct(UserActor(account_id=7))):
        async with SqlAlchemyUnitOfWork(migrated_session_factory, TEST_WORKER) as uow:
            await uow.record_candidates.begin_computation()
            level = await uow.record_candidates._active_session().scalar(text("SHOW transaction_isolation"))

    assert level == "repeatable read"
