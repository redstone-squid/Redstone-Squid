"""Verification-code reservations support consent previews before account linking.

A temporary token holds the code without redeeming it or requiring an account for the reserver.
"""

from collections.abc import AsyncIterator
from functools import partial
from uuid import UUID

import anyio
import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker
from whenever import Instant

from squid.bootstrap.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.accounts.domain import PRIVACY_NOTICE_VERSION, LinkReservation, PrivacyNoticeReceipt
from squid.core.accounts.models import AccountIdentity
from squid.core.builds import models as _build_models  # noqa: F401 — registers `builds` in metadata
from squid.core.builds.infrastructure import tags as _tags  # noqa: F401 — and its relationship targets
from squid.core.persistence.base import Base
from squid.core.unit_of_work import UnitOfWorkFactory
from tests.support.database import TEST_WORKER
from tests.support.unit_of_work import transact

JAVA_UUID = UUID("11111111-1111-1111-1111-111111111111")
CONSENT = PrivacyNoticeReceipt(PRIVACY_NOTICE_VERSION, Instant.from_utc(2026, 8, 4))
CODE = "1234567890"
TTL = 180

_TABLES = [
    Base.metadata.tables["accounts"],
    Base.metadata.tables["account_identities"],
    Base.metadata.tables["discord_title_preferences"],
    Base.metadata.tables["account_profiles"],
    Base.metadata.tables["public_account_redirects"],
    Base.metadata.tables["creator_aliases"],
    Base.metadata.tables["creator_alias_claims"],
    Base.metadata.tables["verification_codes"],
    Base.metadata.tables["verification_attempts"],
    # The preview counts build credits, so the association table and its `builds` parent are real
    # here rather than faked; `builds` only depends on `accounts`, which is already above.
    Base.metadata.tables["builds"],
    Base.metadata.tables["server_settings"],
    Base.metadata.tables["messages"],
    Base.metadata.tables["build_credits"],
]


@pytest.fixture
async def repository(
    async_engine: AsyncEngine,
    async_session_factory: async_sessionmaker[AsyncSession],
) -> AsyncIterator[UnitOfWorkFactory[SqlAlchemyUnitOfWork]]:
    async with async_engine.begin() as connection:
        # `builds` carries an embedding column; the container ships pgvector but only the migration
        # chain creates the extension, and this fixture uses `create_all`.
        await connection.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        await connection.run_sync(Base.metadata.create_all, tables=_TABLES)
    try:
        yield partial(SqlAlchemyUnitOfWork, async_session_factory, TEST_WORKER, verification_code_pepper="pepper")
    finally:
        async with async_engine.begin() as connection:
            await connection.run_sync(Base.metadata.drop_all, tables=list(reversed(_TABLES)))


async def _seed_code(repository: UnitOfWorkFactory[SqlAlchemyUnitOfWork], *, username: str = "Notch") -> None:
    await transact(
        repository,
        lambda uow: uow.accounts.replace_verification_code(minecraft_uuid=JAVA_UUID, code=CODE, username=username),
        commit=True,
    )


async def test_concurrent_reservations_issue_exactly_one_hold(
    repository: UnitOfWorkFactory[SqlAlchemyUnitOfWork],
) -> None:
    await _seed_code(repository)
    start = anyio.Event()
    reservations: list[LinkReservation | None] = []

    async def reserve() -> None:
        await start.wait()
        reservations.append(
            await transact(
                repository, lambda uow: uow.accounts.reserve_verification_code(CODE, ttl_seconds=TTL), commit=True
            )
        )

    async with anyio.create_task_group() as tasks:
        tasks.start_soon(reserve)
        tasks.start_soon(reserve)
        start.set()

    assert len(reservations) == 2
    assert sum(reservation is not None for reservation in reservations) == 1


async def test_releasing_frees_the_code_immediately(repository: UnitOfWorkFactory[SqlAlchemyUnitOfWork]) -> None:
    await _seed_code(repository)
    first = await transact(
        repository, lambda uow: uow.accounts.reserve_verification_code(CODE, ttl_seconds=TTL), commit=True
    )
    assert first is not None

    assert (
        await transact(repository, lambda uow: uow.accounts.release_verification_code(CODE, first.token), commit=True)
        is True
    )
    assert (
        await transact(
            repository, lambda uow: uow.accounts.reserve_verification_code(CODE, ttl_seconds=TTL), commit=True
        )
        is not None
    )


async def test_committing_with_a_lapsed_hold_is_reported_as_such(
    repository: UnitOfWorkFactory[SqlAlchemyUnitOfWork],
) -> None:
    await _seed_code(repository)
    lapsed = await transact(
        repository, lambda uow: uow.accounts.reserve_verification_code(CODE, ttl_seconds=-1), commit=True
    )
    assert lapsed is not None
    account = await transact(
        repository, lambda uow: uow.accounts.create(identities=[AccountIdentity.discord(1)]), commit=True
    )
    assert account.id is not None

    result = await transact(
        repository,
        lambda uow: uow.accounts.consume_code_and_link_account(
            account_id=account.id, code=CODE, consent=CONSENT, reservation_token=lapsed.token
        ),
        commit=True,
    )

    assert result.reservation_expired is True
    assert result.account is None


async def test_committing_with_a_foreign_token_is_refused(repository: UnitOfWorkFactory[SqlAlchemyUnitOfWork]) -> None:
    await _seed_code(repository)
    reservation = await transact(
        repository, lambda uow: uow.accounts.reserve_verification_code(CODE, ttl_seconds=TTL), commit=True
    )
    assert reservation is not None
    account = await transact(
        repository, lambda uow: uow.accounts.create(identities=[AccountIdentity.discord(1)]), commit=True
    )
    assert account.id is not None

    result = await transact(
        repository,
        lambda uow: uow.accounts.consume_code_and_link_account(
            account_id=account.id, code=CODE, consent=CONSENT, reservation_token="wrong"
        ),
        commit=True,
    )

    assert result.reservation_expired is True


async def test_the_token_is_stored_only_as_a_digest(
    repository: UnitOfWorkFactory[SqlAlchemyUnitOfWork], async_session_factory: async_sessionmaker[AsyncSession]
) -> None:
    await _seed_code(repository)
    reservation = await transact(
        repository, lambda uow: uow.accounts.reserve_verification_code(CODE, ttl_seconds=TTL), commit=True
    )
    assert reservation is not None

    async with async_session_factory() as session:
        stored = await session.scalar(select(Base.metadata.tables["verification_codes"].c.reserved_token))

    assert stored is not None
    assert stored != reservation.token
    async with repository() as uow:
        assert stored == uow.accounts.hash_verification_code(reservation.token)
