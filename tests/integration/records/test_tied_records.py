"""Publication keeps one holder, the later ties, and builds that missing facts could promote."""

from datetime import UTC, datetime
from functools import partial

import anyio
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from whenever import Instant

from squid.bootstrap.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.accounts.models import Account
from squid.core.actors import AnonymousActor
from squid.core.builds.domain import BuildStatus
from squid.core.builds.domain.models import BuildKind
from squid.core.builds.models import Door
from squid.core.records.application import RecordComputationService
from squid.core.records.domain import MissingFact, RecordCriterion, RecordFact
from squid.core.records.infrastructure.reads import build_holdings
from tests.support.build_edits import build_edit_session
from tests.support.database import TEST_WORKER


async def test_publication_separates_holder_tied_builds_and_contenders(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    sessions = migrated_session_factory
    async with build_edit_session(sessions) as session:
        account = Account()
        session.add(account)
        await session.flush()

        def door(completed: int | None) -> Door:
            return Door(
                submitter_account_id=account.id,
                submission_status=BuildStatus.APPROVED,
                orientation="Door",
                door_width=2,
                door_height=2,
                width=4,
                height=4,
                depth=4,
                normal_opening_time=10,
                completion_at=None if completed is None else Instant(datetime(completed, 1, 1, tzinfo=UTC)),
            )

        earliest, later, undated = door(2020), door(2022), door(None)
        beaten = door(2018)
        beaten.width = 5
        beaten.normal_opening_time = 11
        session.add_all([earliest, later, undated, beaten])
        await session.flush()
        earliest_id, later_id, undated_id, beaten_id = earliest.id, later.id, undated.id, beaten.id

    factory = partial(SqlAlchemyUnitOfWork, sessions, TEST_WORKER)
    await RecordComputationService(
        uow_factory=factory, actor=AnonymousActor(), compute_limiter=anyio.CapacityLimiter(1)
    ).rebuild(kinds=(BuildKind.DOOR,))

    async with factory() as uow:
        listing = [listed.record for listed in (await uow.record_queries.list_published_records(page_size=50)).items]
        smallest = next(r for r in listing if r.criterion is RecordCriterion.SMALLEST)
        assert smallest
        assert smallest.holder_build_ids == (earliest_id,)
        assert smallest.result.ranking.tied_ids == (later_id,)
        assert smallest.result.ranking.gaps == (MissingFact(undated_id, RecordFact.COMPLETION_AT),)
        gaps = await uow.record_diagnostics.list_gaps(kind=BuildKind.DOOR)
        assert smallest.record_id in {gap.record_id for gap in gaps}

    async with sessions() as session:
        builds = await build_holdings(session, [earliest_id, later_id, undated_id, beaten_id])
    held = next(r for r in builds[earliest_id].held if r.criterion is RecordCriterion.FRONTIER)
    assert held.all_time
    assert held.until is None
    tied = next(r for r in builds[later_id].tied if r.record_id == held.record_id)
    assert (tied.all_time, tied.since) == (True, None)
    former = next(r for r in builds[beaten_id].former if r.record_id == held.record_id)
    assert not former.all_time
    assert former.releases == ()
    assert former.until == datetime(2020, 1, 1, tzinfo=UTC)
