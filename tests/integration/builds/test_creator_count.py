"""Counting the people credited across the public catalogue."""

from functools import partial

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from squid.bootstrap.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.accounts.domain import IdentityProvider
from squid.core.accounts.models import Account, AccountIdentity
from squid.core.builds.domain import BuildStatus
from squid.core.builds.domain.credits import (
    Credit,
    CreditAttribution,
    CreditedName,
    CreditKind,
    CreditRole,
    NoOne,
    ProviderIdentity,
)
from squid.core.builds.models import BuildCredit, OtherBuild
from tests.support.build_edits import build_edit_session
from tests.support.build_edits import transact_build_edit as transact
from tests.support.creator_credits import creator_of
from tests.support.database import TEST_WORKER

LEGACY = CreditAttribution.LEGACY


async def test_creators_count_each_person_on_approved_builds_once(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    repository = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)
    async with build_edit_session(migrated_session_factory) as session:
        eve = Account()
        session.add(eve)
        await session.flush()
        session.add(AccountIdentity(account_id=eve.id, provider=IdentityProvider.DISCORD, subject="42"))
        eve_id = eve.id

    credits = {
        BuildStatus.APPROVED: [
            [
                Credit(who=CreditedName("Alice")),
                Credit(who=CreditedName("Bob"), role=CreditRole.DESIGNER),
                Credit(who=CreditedName("Carol"), role=CreditRole.CONTRIBUTOR),
            ],
            [
                Credit(who=CreditedName("alice")),
                Credit(who=CreditedName("Eve"), attribution=LEGACY),
                Credit(who=CreditedName("Eve Alt"), attribution=LEGACY),
                Credit(who=ProviderIdentity(kind=CreditKind.DISCORD, name="eve#0", subject="42")),
                Credit(who=ProviderIdentity(kind=CreditKind.DISCORD, name="Sam", subject="7")),
                Credit(who=ProviderIdentity(kind=CreditKind.DISCORD, name="Sam", subject="8")),
                Credit(who=NoOne(CreditKind.UNKNOWN)),
                Credit(who=NoOne(CreditKind.COMMON), role=CreditRole.DESIGNER),
            ],
        ],
        BuildStatus.PENDING: [[Credit(who=CreditedName("Dave"))]],
    }
    for status, builds in credits.items():
        for build_credits in builds:
            build = OtherBuild(
                submission_status=status, submitter_account_id=eve_id, credits=build_credits, ai_generated=False
            )
            await transact(repository, lambda uow, build=build: uow.builds.save(build), commit=True)
    async with build_edit_session(migrated_session_factory) as session:
        eve = await creator_of(session, eve_id)
        await session.execute(
            update(BuildCredit)
            .where(BuildCredit.name.in_(("Eve", "Eve Alt")))
            .values(creator_id=eve.id, creator_source="reviewed")
        )

    # Alice under two spellings, Bob, Eve under two claimed names and a Discord identity, and
    # two Discord users who share a name. Credits to no one are nobody.
    assert await transact(repository, lambda uow: uow.build_queries.count_creators()) == 5
