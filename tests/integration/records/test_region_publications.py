"""Regional publications keep the last proven answer across failed analyses and stale runs."""

from dataclasses import replace
from datetime import UTC, datetime
from functools import partial

import pytest
from sqlalchemy import delete, func, select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from squid.bootstrap.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.builds.domain.models import BuildKind
from squid.core.records.application.computation.batch import ComputationBatch
from squid.core.records.application.doors.live import DoorRecordQuery
from squid.core.records.application.doors.region_computation import ComputedDoorRegions
from squid.core.records.domain.regions.openings import DoorRegionResult
from squid.core.records.domain.regions.widths import RegionAnalysisStatus
from squid.core.records.models import DoorRegionAttemptRow, DoorRegionSnapshot
from tests.support.database import TEST_WORKER


async def test_publication_is_atomic_immutable_and_recovers_from_failures(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    factory = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)
    query = DoorRecordQuery()
    async with factory() as uow:
        revision = await uow.record_settings.active_rules_revision_id()
        generation = await uow.record_publication.input_generation(BuildKind.DOOR)
        await uow.commit()
    exact = ComputedDoorRegions(query, None, datetime.now(UTC), (), DoorRegionResult(status=RegionAnalysisStatus.EXACT))
    batch = ComputationBatch(revision, BuildKind.DOOR, generation, frozenset(), (), door_regions=(exact,))
    async with factory() as uow:
        publication = await uow.record_publication.publish(batch)
        await uow.commit()
    async with factory() as uow:
        await uow.record_publication.publish(batch)
        failed = replace(
            exact, result=DoorRegionResult(status=RegionAnalysisStatus.UNSUPPORTED, diagnostic="unknown opening")
        )
        await uow.record_publication.publish(replace(batch, door_regions=(failed,)))
        await uow.record_publication.publish(replace(batch, door_regions=(failed,)))
        current = await uow.record_regions.current(query)
        assert current is not None
        assert current.published is not None
        assert current.published.run_id == publication.run_ids[0]
        assert current.latest.result == failed.result
        assert current.published.snapshot_digest == current.latest.snapshot_digest
        await uow.commit()
    async with factory() as uow:
        await uow.record_publication.publish(batch)
        await uow.record_publication.publish(replace(batch, input_generation=generation - 1, door_regions=()))
        restored = await uow.record_regions.current(query)
        assert restored is not None
        assert restored.latest.result == exact.result
        assert restored.published == current.published
        await uow.record_publication.publish(replace(batch, door_regions=()))
        assert await uow.record_regions.registered() == (query,)
        retired = await uow.record_regions.current(query)
        assert retired is not None
        assert retired.latest.retired
        await uow.record_publication.publish(batch)
        history = await uow.record_regions.history(query, (8, 8, 2))
        assert [entry.retired for entry in history] == [False, True, False]
        assert history[0].run_id == publication.run_ids[0]
        await uow.commit()
    async with migrated_session_factory() as session:
        assert await session.scalar(select(func.count()).select_from(DoorRegionSnapshot)) == 1
        assert await session.scalar(select(func.count()).select_from(DoorRegionAttemptRow)) == 5
        for table in (DoorRegionAttemptRow, DoorRegionSnapshot):
            with pytest.raises(DBAPIError, match="append-only"):
                async with session.begin_nested():
                    await session.execute(delete(table))
