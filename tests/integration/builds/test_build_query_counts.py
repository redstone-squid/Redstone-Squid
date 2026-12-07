"""Build reads batch related data so query cost stays bounded as the page grows."""

from decimal import Decimal
from functools import partial

import pytest
from sqlalchemy import text, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from squid.bootstrap.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.accounts.domain import IdentityProvider
from squid.core.accounts.models import Account, AccountIdentity, CreatorAlias
from squid.core.builds.application.queries import BuildAccess, BuildListSort, PublicBuildSummary
from squid.core.builds.domain import BuildStatus
from squid.core.builds.domain.credits import Credit, CreditKind, CreditRole, name_credits
from squid.core.builds.models import Door, OtherBuild
from squid.core.messages.domain import MessageSnapshot
from squid.core.search.infrastructure.projection import SearchProjectionLoader
from squid.core.versions.infrastructure.catalogue import ReleaseSnapshot
from squid.core.versions.models import Version
from tests.support.build_edits import build_edit_session
from tests.support.build_edits import transact_build_edit as transact
from tests.support.database import TEST_WORKER, record_queries

# Keep the budget independent of page size; fixture data exercises related creator and version loads.
# Category columns load in one extra query per category on the page; the fixtures use only `OtherBuild`.
# Compatible releases, compatibility reports and the release catalogue that collapses releases
# into ranges each load in one query for the whole page; the catalogue is a fingerprint check
# once the process holds a copy, which `_seed` arranges.
_EXPECTED_PAGE_QUERIES = 11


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
        session.add(Version(edition="Java", major_version=1, minor_version=21, patch_number=0, data_version=3953))
        session.add_all(CreatorAlias(name=f"Builder {index}") for index in range(count))
        account_id = account.id

    repository = partial(SqlAlchemyUnitOfWork, session_factory, TEST_WORKER)
    build_ids: list[int] = []
    for index in range(count):
        build = OtherBuild(
            submission_status=BuildStatus.PENDING,
            submitter_account_id=account_id,
            versions=["Java 1.21.0"],
            credits=name_credits([f"Builder {index}"], legacy=True),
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
            lambda uow: uow.builds.list_page(statuses=frozenset({BuildStatus.PENDING}), page_size=50),
        )

    assert len(page.items) == count
    # One more query counts the page's total.
    assert len(statements) == _EXPECTED_PAGE_QUERIES + 1, "\n".join(statements)


async def test_list_summaries_match_whole_builds_for_fewer_queries(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """A summary page reads what summarizing each whole build would, without the aggregate's loads."""
    await _seed(migrated_session_factory, 5)
    repository = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)
    statuses = frozenset({BuildStatus.PENDING})
    builds = await transact(repository, lambda uow: uow.builds.list_page(statuses=statuses, page_size=3))

    with record_queries(migrated_session_factory) as statements:
        page = await transact(repository, lambda uow: uow.builds.list_summaries(statuses=statuses, page_size=3))

    assert page.items == tuple(PublicBuildSummary.from_build(build) for build in builds.items)
    assert (page.total, page.next) == (builds.total, builds.next)
    assert len(statements) < _EXPECTED_PAGE_QUERIES + 1, "\n".join(statements)


async def test_get_access_reads_visibility_in_one_query(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    account_id, build_ids = await _seed(migrated_session_factory, 2)
    repository = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)

    with record_queries(migrated_session_factory) as statements:
        access = await transact(repository, lambda uow: uow.builds.get_access([*reversed(build_ids), -1]))

    assert access == tuple(BuildAccess(build_id, BuildStatus.PENDING, account_id) for build_id in sorted(build_ids))
    assert len(statements) == 1, "\n".join(statements)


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


async def test_get_builds_by_id_preserves_positions_including_duplicates(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Positional results survive batching, including repeats and misses."""
    _, build_ids = await _seed(migrated_session_factory, 2)
    repository = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)

    requested = [build_ids[0], 999_999, build_ids[1], build_ids[0]]
    builds = await transact(repository, lambda uow: uow.builds.get_builds_by_id(requested))

    assert [None if build is None else build.id for build in builds] == [
        build_ids[0],
        None,
        build_ids[1],
        build_ids[0],
    ]


async def test_typed_credits_keep_same_names_separate_and_resolve_verified_subjects(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    account_id, _ = await _seed(migrated_session_factory, 1)
    repository = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)
    credits = [
        Credit(
            name="Alex", kind=CreditKind.DISCORD, subject="123456789", username="alex_d", source_message_id=123456790
        ),
        Credit(name="Alex", kind=CreditKind.MINECRAFT_JAVA, username="Alex", role=CreditRole.LAYOUT),
        Credit(name="Alex"),
    ]
    build = OtherBuild(
        submission_status=BuildStatus.PENDING,
        submitter_account_id=account_id,
        credits=credits,
        source_messages=(
            MessageSnapshot(id=123456790, channel_id=1, guild_id=None, author_id=123456789, content="By Alex"),
        ),
    )
    await transact(repository, lambda uow: uow.builds.save(build), commit=True)
    assert build.id is not None
    loaded = await transact(repository, lambda uow: uow.builds.get_by_id(build.id))
    assert loaded is not None
    assert loaded.credits == credits
    async with migrated_session_factory() as session:
        resolved = (
            await session.execute(text("SELECT name, account_id FROM build_credit_accounts(:id)"), {"id": build.id})
        ).all()
    assert resolved == [("Alex", account_id)]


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
        credits=[Credit(name="Private Discord name", kind=CreditKind.DISCORD, subject="123456789")],
    )
    await transact(repository, lambda uow: uow.builds.save(build), commit=True)
    async with migrated_session_factory() as session:
        account = await session.get(Account, account_id)
        assert account is not None
        public_id = account.public_account_id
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


async def test_reported_volume_is_projected_and_sorted_independently(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    sessions = migrated_session_factory
    async with build_edit_session(sessions) as session:
        account = Account()
        session.add(account)
        await session.flush()
        volume_only = Door(
            submitter_account_id=account.id,
            submission_status=BuildStatus.APPROVED,
            orientation="Door",
            door_width=2,
            door_height=2,
            reported_volume=96,
            reported_volume_approximate=True,
            normal_opening_time=8,
            normal_opening_time_approximate=True,
        )
        with_dimensions = OtherBuild(
            submitter_account_id=account.id,
            submission_status=BuildStatus.APPROVED,
            width=4,
            height=4,
            depth=5,
        )
        session.add_all((volume_only, with_dimensions))
        await session.flush()
        reported_id, calculated_id = volume_only.id, with_dimensions.id

    repository = partial(SqlAlchemyUnitOfWork, sessions, TEST_WORKER)
    statuses = frozenset({BuildStatus.APPROVED})
    async with repository() as uow:
        volume = await uow.builds.list_summaries(statuses=statuses, sort=BuildListSort.SMALLEST_VOLUME, page_size=20)
        reported = await uow.builds.list_summaries(statuses=statuses, sort=BuildListSort.REPORTED_VOLUME, page_size=20)

    assert [item.id for item in volume.items] == [calculated_id, reported_id]
    assert [item.id for item in reported.items] == [reported_id, calculated_id]
    summary = reported.items[0]
    assert summary.dimensions.width is None
    assert summary.volume == summary.reported_volume == 96
    assert summary.volume_approximate
    assert summary.opening_time_approximate

    async with sessions() as session:
        indexed = await SearchProjectionLoader(session).load("build", str(reported_id))
        assert indexed is not None
        values = {value.field: value.value for value in indexed.values}
        assert values["volume"] == values["reported_volume"] == Decimal(96)
        assert not {"width", "height", "depth"} & values.keys()
