"""Build reads batch related data so query cost stays bounded as the page grows."""

from functools import partial

import pytest
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from squid.bootstrap.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.accounts.domain import IdentityProvider
from squid.core.accounts.models import Account, AccountIdentity
from squid.core.builds.domain import BuildStatus
from squid.core.builds.domain.credits import Credit, CreditKind, ProviderIdentity, name_credits
from squid.core.builds.models import OtherBuild
from squid.core.creators.models import CreditedNameEntry
from squid.core.versions.infrastructure.catalogue import ReleaseSnapshot
from squid.core.versions.models import Version
from tests.support.build_edits import build_edit_session
from tests.support.build_edits import transact_build_edit as transact
from tests.support.creator_credits import creator_of
from tests.support.database import TEST_WORKER, record_queries
from tests.support.releases import declared

# Keep the budget independent of page size; fixture data exercises related creator and version loads.
# Category columns load in one extra query per category on the page; the fixtures use only `OtherBuild`.
# Entries in other catalogues, compatible releases, compatibility reports and the release catalogue that collapses releases
# into ranges each load in one query for the whole page; the catalogue is a fingerprint check
# once the process holds a copy, which `_seed` arranges.
_EXPECTED_PAGE_QUERIES = 13


async def _seed(session_factory: async_sessionmaker[AsyncSession], count: int) -> tuple[int, list[int]]:
    """Create builds with distinct creators but a shared version and submitter."""
    async with build_edit_session(session_factory) as session:
        account = Account()
        session.add(account)
        await session.flush()
        session.add(
            AccountIdentity(
                account_id=account.id,
                provider=IdentityProvider.DISCORD,
                subject="123456789",
            )
        )
        session.add(Version(edition="Java", label="1.21.0", sort_order=102100, data_version=3953))
        session.add_all(CreditedNameEntry(name=f"Builder {index}") for index in range(count))
        account_id = account.id

    repository = partial(SqlAlchemyUnitOfWork, session_factory, TEST_WORKER)
    build_ids: list[int] = []
    for index in range(count):
        build = OtherBuild(
            submission_status=BuildStatus.PENDING,
            submitter_account_id=account_id,
            version_spec_json=declared("Java 1.21.0"),
            credits=name_credits([f"Builder {index}"]),
            ai_generated=False,
        )
        await transact(
            repository,
            lambda uow, build=build: uow.builds.save(build),
            commit=True,
        )
        assert build.id is not None
        build_ids.append(build.id)
    async with session_factory() as session:
        await ReleaseSnapshot.load(session)
    return account_id, build_ids


@pytest.mark.parametrize("count", [1, 5])
async def test_list_page_query_count_does_not_grow_with_the_page(
    migrated_session_factory: async_sessionmaker[AsyncSession],
    count: int,
) -> None:
    """Reading a page costs the same number of queries at any page size."""
    await _seed(migrated_session_factory, count)
    repository = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)

    with record_queries(migrated_session_factory) as statements:
        page = await transact(
            repository,
            lambda uow: uow.build_queries.list_page(statuses=frozenset({BuildStatus.PENDING}), page_size=50),
        )

    assert len(page.items) == count
    assert page.total == count
    assert len(statements) == _EXPECTED_PAGE_QUERIES, "\n".join(statements)


async def test_get_many_batches_cross_context_loads(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    _, build_ids = await _seed(migrated_session_factory, 5)
    repository = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)

    with record_queries(migrated_session_factory) as statements:
        builds = await transact(repository, lambda uow: uow.builds.get_many(build_ids))

    assert [build.id for build in builds] == build_ids
    assert [build.creators_ign for build in builds] == [[f"Builder {index}"] for index in range(5)]
    assert all(build.versions == ["Java 1.21.0"] for build in builds)
    assert all(build.submitter_discord_id == 123456789 for build in builds)
    assert len(statements) == _EXPECTED_PAGE_QUERIES, "\n".join(statements)


async def test_private_provider_identity_does_not_reveal_credit_ownership_on_a_public_profile(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    account_id, _ = await _seed(migrated_session_factory, 1)
    repository = partial(
        SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER, verification_code_pepper="test-pepper"
    )
    build = OtherBuild(
        submission_status=BuildStatus.APPROVED,
        submitter_account_id=account_id,
        credits=[
            Credit(who=ProviderIdentity(kind=CreditKind.DISCORD, name="Private Discord name", subject="123456789"))
        ],
    )
    await transact(repository, lambda uow: uow.builds.save(build), commit=True)
    async with migrated_session_factory() as session:
        public_id = (await creator_of(session, account_id)).public_id
        await session.commit()
    profile = await transact(repository, lambda uow: uow.accounts.get_creator_profile_record(public_id))
    assert profile is not None
    assert [alias.name for alias in profile.aliases] == ["Private Discord name"]
    async with migrated_session_factory() as session:
        await session.execute(
            update(AccountIdentity).where(AccountIdentity.account_id == account_id).values(is_public=False)
        )
        await session.commit()
    profile = await transact(repository, lambda uow: uow.accounts.get_creator_profile_record(public_id))
    assert profile is not None
    assert profile.aliases == ()
