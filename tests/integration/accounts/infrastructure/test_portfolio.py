"""An account's portfolio of published builds against the migrated schema."""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from squid.core.accounts.models import Account
from squid.core.auth.infrastructure.viewer import PostgresViewerRepository
from squid.core.builds.domain import BuildStatus
from squid.core.builds.models import Build, OtherBuild
from squid.core.pagination import FIRST_PAGE
from tests.support.build_edits import build_edit_session
from tests.support.creator_credits import publish_credits


async def test_portfolio_lists_published_builds_the_account_submitted_or_is_credited_on(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    sessions = migrated_session_factory
    async with sessions.begin() as session:
        creator = Account()
        session.add(creator)
        await session.flush()
        creator_id = creator.id
    (credit,) = await publish_credits(sessions, ["Red"], owner=creator_id)
    async with build_edit_session(sessions) as session:
        submitter = await session.scalar(select(Build.submitter_account_id).where(Build.id == credit.build_id))
        assert submitter is not None
        pending = OtherBuild(submission_status=BuildStatus.PENDING, submitter_account_id=submitter, ai_generated=False)
        session.add(pending)

    async with sessions() as session:
        views = PostgresViewerRepository(lambda: session)
        credited = await views.portfolio(creator_id, FIRST_PAGE, 10)
        submitted = await views.portfolio(submitter, FIRST_PAGE, 10)

    assert [(row.build_id, row.roles) for row in credited.items] == [(credit.build_id, (credit.role,))]
    assert [(row.build_id, row.roles) for row in submitted.items] == [(credit.build_id, ())]
    assert submitted.total == 1
