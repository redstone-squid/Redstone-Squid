"""A tag that excludes a build from records keeps it out of every record candidate list."""

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from squid.bootstrap.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.accounts.models import Account
from squid.core.builds.domain import BuildStatus
from squid.core.builds.models import Door
from squid.core.records.domain import BuildKind
from squid.core.records.infrastructure.candidates import PostgresRecordCandidateRepository
from squid.core.tags.domain.official import Trait
from squid.core.tags.infrastructure.official import sync_official_tags
from squid.core.tags.models import TagDefinition
from squid.core.tags.official import OFFICIAL_TAGS
from tests.support.build_edits import build_edit_session
from tests.support.database import TEST_WORKER


async def test_excluded_builds_are_not_record_candidates(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    sessions = migrated_session_factory
    [excluding] = OFFICIAL_TAGS.with_trait(Trait.EXCLUDED_FROM_RECORDS)
    async with sessions.begin() as session:
        await sync_official_tags(session, OFFICIAL_TAGS)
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
        for door in doors:
            await uow.builds.save(door)
        await uow.commit()
    joke, kept = doors
    async with build_edit_session(sessions) as session:
        tag_id = await session.scalar(select(TagDefinition.id).where(TagDefinition.stable_key == excluding))
        await session.execute(
            text(
                "INSERT INTO build_tag_assignments (build_id, tag_id, value_type, origin) VALUES (:build, :tag, 'none', 'moderated')"
            ),
            {"build": joke.id, "tag": tag_id},
        )
    async with sessions() as session:
        candidates = await PostgresRecordCandidateRepository(lambda: session).list_confirmed(BuildKind.DOOR)

    assert [candidate.candidate.build_id for candidate in candidates] == [kept.id]
