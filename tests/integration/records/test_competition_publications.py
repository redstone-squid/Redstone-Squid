"""Regional publications keep the last proven answer across failed analyses and stale runs."""

from dataclasses import replace
from datetime import UTC, datetime
from functools import partial

import pytest
from sqlalchemy import delete, func, select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from squid.core.pagination import FIRST_PAGE
from squid.core.persistence.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.records.application.competition import ComputedDoorCompetition
from squid.core.records.application.competition_publications import DoorCompetition
from squid.core.records.application.models import ComputationBatch
from squid.core.records.domain import BuildKind
from squid.core.records.domain.opening_regions import DoorRegionResult
from squid.core.records.domain.regions import RegionAnalysisStatus
from squid.core.records.models import DoorCompetitionAttempt, DoorCompetitionSnapshot


async def test_publication_is_atomic_immutable_and_recovers_from_failures(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    factory = partial(SqlAlchemyUnitOfWork, migrated_session_factory)
    competition = DoorCompetition()
    async with factory() as uow:
        revision = await uow.records.active_rules_revision_id()
        generation = await uow.records.input_generation(BuildKind.DOOR)
        await uow.commit()
    exact = ComputedDoorCompetition(
        competition, None, datetime.now(UTC), (), DoorRegionResult(status=RegionAnalysisStatus.EXACT)
    )
    batch = ComputationBatch(revision, BuildKind.DOOR, generation, frozenset(), (), door_competitions=(exact,))
    async with factory() as uow:
        publication = await uow.records.publish(batch)
        await uow.commit()
    async with factory() as uow:
        await uow.records.publish(batch)
        failed = replace(
            exact, result=DoorRegionResult(status=RegionAnalysisStatus.UNSUPPORTED, diagnostic="unknown opening")
        )
        await uow.records.publish(replace(batch, door_competitions=(failed,)))
        await uow.records.publish(replace(batch, door_competitions=(failed,)))
        current = await uow.record_competitions.current(competition)
        assert current is not None
        assert current.published is not None
        assert current.published.run_id == publication.run_ids[0]
        assert current.latest.result == failed.result
        assert current.published.snapshot_digest == current.latest.snapshot_digest
        await uow.commit()
    async with factory() as uow:
        await uow.records.publish(batch)
        await uow.records.publish(replace(batch, input_generation=generation - 1, door_competitions=()))
        listing = await uow.record_competitions.list_current(selector=FIRST_PAGE, page_size=20)
        assert listing.total == 1
        assert listing.items[0].latest.result == exact.result
        assert listing.items[0].published == current.published
        await uow.records.publish(replace(batch, door_competitions=()))
        assert await uow.record_competitions.registered() == (competition,)
        retired = await uow.record_competitions.list_current(selector=FIRST_PAGE, page_size=20)
        assert retired.total == 0
        await uow.records.publish(batch)
        history = await uow.record_competitions.history(competition, (8, 8, 2))
        assert [entry.retired for entry in history] == [False, True, False]
        assert history[0].run_id == publication.run_ids[0]
        await uow.commit()
    async with migrated_session_factory() as session:
        assert await session.scalar(select(func.count()).select_from(DoorCompetitionSnapshot)) == 1
        assert await session.scalar(select(func.count()).select_from(DoorCompetitionAttempt)) == 5
        for table in (DoorCompetitionAttempt, DoorCompetitionSnapshot):
            with pytest.raises(DBAPIError, match="append-only"):
                async with session.begin_nested():
                    await session.execute(delete(table))
