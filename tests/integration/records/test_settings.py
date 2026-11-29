"""Current records follow the latest Java release in the catalogue."""

from collections.abc import Sequence
from functools import partial

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from squid.core.actors import ActingContext, AnonymousActor, UserActor
from squid.core.permissions.application.services import PermissionService
from squid.core.persistence.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.records.application.expansion_regions import DoorRangeAnalysis, DoorRangeQuery, analyze_door_widths
from squid.core.records.application.models import CandidateBuild, ComputationBatch
from squid.core.records.application.range_publication import RangePublicationService
from squid.core.records.application.services import RecordComputationService
from squid.core.records.domain import BuildKind
from squid.core.records.infrastructure.range_analyzer import SubprocessRangeAnalyzer
from squid.core.records.models import DoorRangeRecomputeQueueItem, RecordRecomputeQueueItem, RecordSettings
from squid.core.versions.models import Version
from tests.support.public_builds import NoPublicBuilds


async def test_pin_invalidates_both_kinds_and_is_not_changed_by_fixed_publications(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    sessions = migrated_session_factory
    factory = partial(SqlAlchemyUnitOfWork, sessions)
    async with sessions.begin() as session:
        current = Version(edition="Java", major_version=1, minor_version=21, patch_number=0)
        other = Version(edition="Java", major_version=1, minor_version=20, patch_number=0)
        session.add_all((current, other, Version(edition="Bedrock", major_version=30, minor_version=0, patch_number=0)))
        await session.flush()
        current_id, other_id = current.id, other.id

    async with factory() as uow:
        revision = await uow.records.active_rules_revision_id()
        query_id = await uow.record_ranges.register(DoorRangeQuery(height=3))
        leases = [await uow.records.claim_recompute(limit=10)]
        await uow.commit()
    async with sessions() as session:
        settings = await session.get(RecordSettings, 1)
        assert settings is not None
        assert settings.current_version_id == current_id
        assert settings.revision == 1
        kinds = set((await session.scalars(select(RecordRecomputeQueueItem.build_kind))).all())
        assert kinds == {BuildKind.DOOR, BuildKind.EXTENDER}
        assert await session.get(DoorRangeRecomputeQueueItem, query_id) is not None

    async with factory() as uow:
        leases.append(await uow.records.claim_recompute(limit=10))
        await uow.commit()
    assert {lease.kind for lease in leases} == {BuildKind.DOOR, BuildKind.EXTENDER}
    async with factory() as uow:
        await uow.records.refresh_current_version()
        await uow.records.publish(ComputationBatch(revision, BuildKind.DOOR, 0, frozenset({(other_id, "door")}), ()))
        await uow.commit()
    async with factory() as uow:
        assert await uow.records.active_current_version_id() == current_id
        for lease in leases:
            await uow.records.complete_recompute(lease)
        await uow.commit()
    async with sessions() as session:
        assert (await session.scalars(select(RecordRecomputeQueueItem))).all() == []
        settings = await session.get(RecordSettings, 1)
        assert settings is not None
        assert settings.revision == 1


async def test_current_ranges_follow_the_pin_without_changing_fixed_queries(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    sessions = migrated_session_factory
    factory = partial(SqlAlchemyUnitOfWork, sessions)
    async with sessions.begin() as session:
        first = Version(edition="Java", major_version=1, minor_version=21, patch_number=0)
        second = Version(edition="Java", major_version=1, minor_version=22, patch_number=0)
        session.add(first)
        await session.flush()
        first_id = first.id
    async with factory() as uow:
        await uow.records.refresh_current_version()
        await uow.commit()

    class PinChangingAnalyzer:
        changed = False

        async def analyze(self, sources: Sequence[CandidateBuild], query: DoorRangeQuery) -> DoorRangeAnalysis:
            if query.follow_current_version and not self.changed:
                async with sessions.begin() as session:
                    session.add(second)
                    await session.flush()
                    self.second_id = second.id
                async with factory() as uow:
                    await uow.records.refresh_current_version()
                    await uow.commit()
                self.changed = True
            return analyze_door_widths(sources, height=query.height)

    analyzer = PinChangingAnalyzer()
    publisher = RangePublicationService(
        RecordComputationService(uow_factory=factory),
        PermissionService(uow_factory=factory),
        uow_factory=factory,
        analyzer=analyzer,
        builds=NoPublicBuilds(),
    )
    fixed = await publisher.publish(
        DoorRangeQuery(height=3, version_id=first_id), context=ActingContext.direct(AnonymousActor())
    )
    current = await publisher.publish(
        DoorRangeQuery(height=3, follow_current_version=True), context=ActingContext.direct(AnonymousActor())
    )
    assert current.query_id != fixed.query_id
    assert current.active is None
    assert current.latest is not None
    assert current.latest.resolved_version_id == first_id
    assert fixed.active is not None
    assert fixed.active.resolved_version_id == first_id

    await publisher.process_queue(context=ActingContext.worker("test-worker"))

    current = await publisher.get(current.query_id, context=ActingContext.direct(AnonymousActor()))
    fixed = await publisher.get(fixed.query_id, context=ActingContext.direct(AnonymousActor()))
    assert current is not None
    assert current.active is not None
    assert current.active.resolved_version_id == analyzer.second_id
    assert fixed is not None
    assert fixed.active is not None
    assert fixed.active.resolved_version_id == first_id


async def test_current_range_without_a_pin_stays_pending(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    factory = partial(SqlAlchemyUnitOfWork, migrated_session_factory)
    publisher = RangePublicationService(
        RecordComputationService(uow_factory=factory),
        PermissionService(uow_factory=factory),
        uow_factory=factory,
        analyzer=SubprocessRangeAnalyzer(),
        builds=NoPublicBuilds(),
    )
    query_id = await publisher.register(
        DoorRangeQuery(height=3, follow_current_version=True),
        context=ActingContext.direct(UserActor(is_bot_owner=True, account_id=7)),
    )
    assert await publisher.process_queue(context=ActingContext.worker("test-worker")) == (0, 1)
    publication = await publisher.get(query_id, context=ActingContext.direct(AnonymousActor()))
    assert publication is not None
    assert publication.active is None
    assert publication.latest is not None
    assert publication.latest.error == "current_version_unset"
