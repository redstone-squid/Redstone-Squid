"""Account reads batch identities and claimants."""

from functools import partial

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from whenever import Instant

from squid.bootstrap.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.accounts.domain import PRIVACY_NOTICE_VERSION, PrivacyNoticeReceipt
from squid.core.accounts.models import AccountIdentity as AccountIdentityValue
from squid.core.pagination import FIRST_PAGE
from squid.core.unit_of_work import UnitOfWorkFactory
from tests.support.build_edits import transact_build_edit as transact
from tests.support.creator_credits import publish_credits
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


async def test_pending_claims_with_claimants_does_not_scale_with_queue_length(
    repository: UnitOfWorkFactory[SqlAlchemyUnitOfWork],
    async_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Presenting a claimant as more than an internal ID must not cost a query per claim."""
    await publish_credits(async_session_factory, [f"Name{index}" for index in range(4)])

    for discord_id in range(1, 5):
        account = await transact(
            repository,
            lambda uow, discord_id=discord_id: uow.accounts.create(
                consent=CONSENT, identities=(AccountIdentityValue.discord(discord_id),)
            ),
            commit=True,
        )
        assert account.id is not None
        await transact(
            repository,
            lambda uow, discord_id=discord_id, account=account: uow.accounts.request_claim(
                name=f"Name{discord_id - 1}", account_id=account.id
            ),
            commit=True,
        )

    first = await transact(
        repository, lambda uow: uow.accounts.claim_page(account_id=None, selector=FIRST_PAGE, page_size=2)
    )
    assert first.next is not None
    assert first.next.cursor is not None
    selector = first.next.selector()
    second = await transact(
        repository, lambda uow: uow.accounts.claim_page(account_id=None, selector=selector, page_size=2)
    )
    assert first.total == second.total == 4
    assert len({claim.id for claim in (*first.items, *second.items)}) == 4
    assert all(claim.claimant is not None for claim in second.items)
    own = await transact(
        repository,
        lambda uow: uow.accounts.claim_page(account_id=first.items[0].account_id, selector=FIRST_PAGE, page_size=2),
    )
    assert [claim.id for claim in own.items] == [first.items[0].id]
    assert own.total == 1

    with record_queries(async_session_factory) as statements:
        claims = await transact(repository, lambda uow: uow.accounts.pending_claims(with_claimants=True))

    assert len(claims) == 4
    assert all(claim.claimant is not None for claim in claims)
    # The claim/alias join, then the account and identity batches.
    assert len(_selects(statements)) == 3, _selects(statements)
