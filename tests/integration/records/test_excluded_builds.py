"""Record eligibility is independent of approval."""

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from squid.bootstrap.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.accounts.models import Account
from squid.core.builds.domain import BuildStatus
from squid.core.builds.domain.models import BuildKind
from squid.core.builds.models import Door
from squid.core.records.infrastructure.candidates import PostgresRecordCandidateRepository
from tests.support.database import TEST_WORKER


async def test_excluded_builds_are_not_record_candidates(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    sessions = migrated_session_factory
    async with sessions.begin() as session:
        account = Account()
        session.add(account)
    async with SqlAlchemyUnitOfWork(sessions, TEST_WORKER) as uow, uow.builds.editing(actor="test", source="test"):
        doors = [
            Door(
                submitter_account_id=account.id,
                submission_status=BuildStatus.APPROVED,
                orientation="Door",
                door_width=2,
                door_height=2,
            )
            for _ in range(2)
        ]
        doors[0].record_eligible = False
        for door in doors:
            await uow.builds.save(door)
        await uow.commit()
    _, kept = doors
    async with sessions() as session:
        candidates = await PostgresRecordCandidateRepository(lambda: session).list_confirmed(BuildKind.DOOR)

    assert [candidate.candidate.build_id for candidate in candidates] == [kept.id]
