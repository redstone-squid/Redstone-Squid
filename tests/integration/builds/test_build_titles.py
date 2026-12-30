"""Build screens pair builds with the record titles records publishes for them."""

from functools import partial

import anyio
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from squid.bootstrap.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.accounts.models import Account
from squid.core.actors import ActingContext, AnonymousActor
from squid.core.builds.application.queries import BuildQueryService
from squid.core.builds.domain import BuildListFilters, BuildStatus
from squid.core.builds.domain.models import BuildKind
from squid.core.builds.models import Door
from squid.core.catalogue.application import CatalogueStatsService
from squid.core.permissions.application import PermissionService
from squid.core.records.application import PublicRecordQueryService, RecordComputationService
from squid.core.records.domain.holdings import BuildHoldings
from tests.support.build_edits import build_edit_session
from tests.support.database import TEST_WORKER


class NoSemanticSearch:
    async def find_build_id(self, query: str) -> int | None:
        return None


async def test_summaries_details_and_creator_stats_show_titles_of_approved_builds(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    sessions = migrated_session_factory
    async with build_edit_session(sessions) as session:
        account = Account()
        session.add(account)
        await session.flush()
        door = Door(
            submitter_account_id=account.id,
            submission_status=BuildStatus.APPROVED,
            orientation="Door",
            door_width=2,
            door_height=2,
            width=4,
            height=4,
            depth=4,
            normal_opening_time=10,
        )
        session.add(door)
        await session.flush()
        door_id = door.id
    factory = partial(SqlAlchemyUnitOfWork, sessions, TEST_WORKER)
    context = ActingContext.direct(AnonymousActor())
    await RecordComputationService(
        uow_factory=factory, actor=context.effective, compute_limiter=anyio.CapacityLimiter(1)
    ).rebuild(kinds=(BuildKind.DOOR,))
    builds = BuildQueryService(
        NoSemanticSearch(), PermissionService(uow_factory=factory), uow_factory=factory, actor=context.effective
    )
    records = PublicRecordQueryService(builds, uow_factory=factory)
    statistics = CatalogueStatsService(uow_factory=factory)

    titles = await records.build_holdings(door_id)
    assert titles.held
    (summary,) = await builds.get_public_summaries((door_id,))
    assert summary.holds_record
    page = await builds.list_summaries(statuses=frozenset({BuildStatus.APPROVED}))
    assert [item.holds_record for item in page.items] == [True]
    stats = await statistics.creator_stats(BuildListFilters())
    assert (stats.build_count, stats.record_builds, (await statistics.stats()).record_builds) == (1, 1, 1)
    # An unrestricted door's records are all headlines.
    assert all(title.headline and not title.restrictions for title in titles.held)
    assert {t.record_id for group in stats.records for t in group.holdings} == {t.record_id for t in titles.held}
    assert [holder.build_id for holder in stats.record_holders] == [door_id]

    # Withdrawing a build keeps its published outcomes but hides its titles.
    async with build_edit_session(sessions) as session:
        withdrawn = await session.get(Door, door_id)
        assert withdrawn is not None
        withdrawn.submission_status = BuildStatus.REJECTED
    assert await records.build_holdings(door_id) == BuildHoldings()
