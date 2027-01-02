"""Account reads batch identities and claimants."""

from functools import partial

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from whenever import Instant

from squid.bootstrap.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.accounts.domain import PRIVACY_NOTICE_VERSION, PrivacyNoticeReceipt
from squid.core.accounts.models import AccountIdentity as AccountIdentityValue
from squid.core.unit_of_work import UnitOfWorkFactory
from tests.support.build_edits import transact_build_edit as transact
from tests.support.database import TEST_WORKER, record_queries

CONSENT = PrivacyNoticeReceipt(PRIVACY_NOTICE_VERSION, Instant.from_utc(2026, 8, 4))


def _selects(statements: list[str]) -> list[str]:
    return [statement for statement in statements if statement.lstrip().upper().startswith("SELECT")]


@pytest.fixture
def async_session_factory(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> async_sessionmaker[AsyncSession]:
    return migrated_session_factory


@pytest.fixture
def repository(async_session_factory: async_sessionmaker[AsyncSession]) -> UnitOfWorkFactory[SqlAlchemyUnitOfWork]:
    return partial(SqlAlchemyUnitOfWork, async_session_factory, TEST_WORKER, verification_code_pepper="pepper")


async def test_get_many_costs_two_queries_regardless_of_account_count(
    repository: UnitOfWorkFactory[SqlAlchemyUnitOfWork],
    async_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    account_ids = []
    for discord_id in range(1, 6):
        account = await transact(
            repository,
            lambda uow, discord_id=discord_id: uow.accounts.create(
                consent=CONSENT, identities=(AccountIdentityValue.discord(discord_id),)
            ),
            commit=True,
        )
        assert account.id is not None
        account_ids.append(account.id)

    with record_queries(async_session_factory) as statements:
        loaded = await transact(repository, lambda uow: uow.accounts.map_by_id(account_ids))

    assert set(loaded) == set(account_ids)
    assert len(_selects(statements)) == 2, _selects(statements)
