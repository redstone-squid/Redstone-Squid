"""Creator typeahead matches normalized names and public identities."""

# ruff: noqa: RUF001  Confusable and compatibility characters are the subject
# matter here: they are the inputs whose folding this file exists to pin.

from functools import partial

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from squid.bootstrap.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.accounts.models import Account, AccountIdentity, AccountProfile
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


async def test_an_account_without_builds_can_be_nominated_by_visible_identity_or_public_id(
    async_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with async_session_factory.begin() as session:
        account = Account()
        session.add(account)
        await session.flush()
        public_id = str(account.public_account_id)
        identity = AccountIdentity.discord(123)
        identity.display_name = "RedFox"
        identity.account_id = account.id
        session.add(identity)
    queries = SuggestionQueryService(uow_factory=partial(SqlAlchemyUnitOfWork, async_session_factory, TEST_WORKER))
    assert await queries.creator_profiles("RedF", limit=5) == [(public_id, "RedFox")]
    assert await queries.creator_profiles(public_id, limit=5) == [(public_id, public_id)]
    async with async_session_factory.begin() as session:
        linked = await session.get_one(AccountIdentity, identity.id)
        linked.is_public = False
    assert not await queries.creator_profiles("RedF", limit=5)
    async with async_session_factory.begin() as session:
        session.add(AccountProfile(account_id=account.id, hidden=True))
    assert not await queries.creator_profiles(public_id, limit=5)


async def test_name_choices_do_not_imply_account_ownership(
    async_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await seed(async_session_factory)
    repository = SuggestionQueryService(uow_factory=partial(SqlAlchemyUnitOfWork, async_session_factory, TEST_WORKER))

    assert await repository.creators("Ａlice", limit=10) == ["Ａlice"]
    assert await repository.creators("Notch", limit=10) == ["Notch"]


async def test_results_are_bounded(
    async_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await seed(async_session_factory)
    repository = SuggestionQueryService(uow_factory=partial(SqlAlchemyUnitOfWork, async_session_factory, TEST_WORKER))

    assert len(await repository.creators("builder", limit=5)) == 5


async def test_wildcards_in_the_query_are_escaped(
    async_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """`%` is a literal a user can type, not a match-anything the typeahead should honour."""
    await seed(async_session_factory)
    repository = SuggestionQueryService(uow_factory=partial(SqlAlchemyUnitOfWork, async_session_factory, TEST_WORKER))

    assert await repository.creators("%", limit=10) == []
    assert await repository.creators("Buil%er", limit=10) == []


async def test_staff_account_picker_ranks_exact_handles_before_prefixes(
    async_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with async_session_factory.begin() as session:
        accounts = [Account(), Account()]
        session.add_all(accounts)
        await session.flush()
        for index, name in enumerate(("Foxglove", "Fox", "FoxTwo")):
            account = accounts[min(index, 1)]
            identity = AccountIdentity.discord(index + 1)
            identity.account_id = account.id
            identity.display_name = name
            session.add(identity)
        session.add(AccountProfile(account_id=accounts[1].id, display_name="Builder"))
        exact_id = accounts[1].public_account_id

    queries = SuggestionQueryService(uow_factory=partial(SqlAlchemyUnitOfWork, async_session_factory, TEST_WORKER))
    assert await queries.accounts(" FOX ", limit=1) == [(exact_id, "Builder")]
    assert len(await queries.accounts("fox", limit=10)) == 2
    assert await queries.accounts(str(exact_id), limit=1) == [(exact_id, "Builder")]
    assert await queries.accounts("%", limit=10) == []
    assert await queries.accounts(" ", limit=10) == []
