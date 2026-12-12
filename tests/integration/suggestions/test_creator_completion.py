"""Creator typeahead matches normalized names and public identities."""

# ruff: noqa: RUF001  Confusable and compatibility characters are the subject
# matter here: they are the inputs whose folding this file exists to pin.

from functools import partial

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from squid.bootstrap.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.accounts.models import Account
from squid.core.suggestions.application.queries import SuggestionQueryService
from tests.support.creator_credits import publish_credits
from tests.support.database import TEST_WORKER

pytestmark = pytest.mark.asyncio


@pytest.fixture
def async_session_factory(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> async_sessionmaker[AsyncSession]:
    return migrated_session_factory


async def seed(session_factory: async_sessionmaker[AsyncSession]) -> None:
    async with session_factory.begin() as session:
        account = Account()
        session.add(account)
        await session.flush()
    await publish_credits(session_factory, ["Notch", "ΣΣ", "Straße", *(f"Builder {i}" for i in range(12))])
    await publish_credits(session_factory, ["Ａlice"], owner=account.id)


async def test_prefix_matches_across_compatibility_and_case_folding(
    async_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """The query is folded by `fold_creator_name`, so it reaches names `casefold` unified."""
    await seed(async_session_factory)
    repository = SuggestionQueryService(uow_factory=partial(SqlAlchemyUnitOfWork, async_session_factory, TEST_WORKER))

    assert await repository.creators("Σς", limit=10) == ["ΣΣ"]
    assert await repository.creators("strasse", limit=10) == ["Straße"]
    assert await repository.creators("alice", limit=10) == ["Ａlice"]


async def test_public_profile_search_matches_every_alias_and_escapes_wildcards(
    async_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with async_session_factory.begin() as session:
        account = Account()
        session.add(account)
        await session.flush()
        public_id = str(account.public_account_id)
    await publish_credits(async_session_factory, ["Alpha", "Zulu"], owner=account.id)
    repository = SuggestionQueryService(uow_factory=partial(SqlAlchemyUnitOfWork, async_session_factory, TEST_WORKER))
    assert await repository.creator_profiles("zul", limit=10) == [(public_id, "Zulu")]
    assert await repository.creator_profiles("%", limit=10) == []
    assert len(await repository.creator_profiles("", limit=10)) == 1


async def test_name_choices_do_not_imply_account_ownership(
    async_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await seed(async_session_factory)
    repository = SuggestionQueryService(uow_factory=partial(SqlAlchemyUnitOfWork, async_session_factory, TEST_WORKER))

    assert await repository.creators("Ａlice", limit=10) == ["Ａlice"]
    assert await repository.creators("Notch", limit=10) == ["Notch"]
