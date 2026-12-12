"""PostgreSQL coverage for the API-key persistence boundary."""

from collections.abc import AsyncGenerator
from functools import partial

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from squid.bootstrap.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.accounts.models import Account
from squid.core.actors import WorkerActor
from squid.core.auth.application import ApiKeyService
from squid.core.auth.models.entities import ApiKey
from squid.core.persistence.base import Base
from tests.support.database import TEST_WORKER
from tests.support.schema import model_tables

_TABLES = model_tables(Account, ApiKey)


@pytest.fixture
async def api_key_tables(async_engine: AsyncEngine) -> AsyncGenerator[None]:
    async with async_engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all, tables=_TABLES)
    try:
        yield
    finally:
        async with async_engine.begin() as connection:
            await connection.run_sync(Base.metadata.drop_all, tables=list(reversed(_TABLES)))


async def test_issue_persists_one_sorted_array_for_duplicate_unsorted_scopes(
    api_key_tables: None,
    async_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    del api_key_tables
    service = ApiKeyService(
        "test-api-key-pepper",
        uow_factory=partial(SqlAlchemyUnitOfWork, async_session_factory, TEST_WORKER),
        token_bytes=lambda size: b"x" * size,
        actor=WorkerActor(worker_name="api-key-bootstrap"),
    )

    issued = await service.issue(
        label="CI", scopes=["vote.poll.cast", " build.submission.read ", "vote.poll.cast", "account.self.read"]
    )

    async with async_session_factory() as session:
        stored = await session.scalar(
            text("SELECT scopes FROM api_keys WHERE key_id = :key_id"), {"key_id": issued.key.key_id}
        )
    assert stored == ["account.self.read", "build.submission.read", "vote.poll.cast"]


async def test_rotate_and_retire_service_credential(
    api_key_tables: None,
    async_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    service = ApiKeyService(
        "test-pepper",
        uow_factory=partial(SqlAlchemyUnitOfWork, async_session_factory, TEST_WORKER),
        actor=WorkerActor(worker_name="api-key-operator"),
    )
    old = await service.issue(label="collector", scopes=["build.submission.read"])
    new = await service.issue(label="collector v2", scopes=["build.submission.read"])
    assert await service.authenticate(new.token)
    assert await service.revoke(old.key.key_id)
    first, second = await service.list_keys()
    assert first.key_id == old.key.key_id
    assert first.revoked_at is not None
    assert second.key_id == new.key.key_id
    assert second.last_used_at is not None
    assert await service.revoke(old.key.key_id)
    assert (await service.list_keys())[0].revoked_at == first.revoked_at
    assert await service.authenticate(old.token) is None
    assert await service.authenticate(new.token)
    assert not await service.revoke("unknown-key")
