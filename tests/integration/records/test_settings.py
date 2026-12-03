"""Current records follow the latest Java release in the catalogue."""

from collections.abc import Sequence
from functools import partial

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from squid.core.accounts.models import Account
from squid.core.actors import ActingContext, AnonymousActor, UserActor
from squid.core.builds.domain import BuildStatus
from squid.core.builds.models import BuildVersion, Door
from squid.core.errors import ConflictError, NotFoundError
from squid.core.permissions.application.services import PermissionService
from squid.core.persistence.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.records.application import RecordComputationService
from squid.core.records.application.doors.range_analysis import DoorRangeAnalysis, DoorRangeQuery, analyze_door_widths
from squid.core.records.application.doors.range_publication import RangePublicationService
from squid.core.records.application.models import (
    CandidateBuild,
    ComputationBatch,
    RecordEditionReleases,
    RecordListFilters,
    RecordRelease,
    RecordReleaseAlias,
)
from squid.core.records.domain import BuildKind, RecordCriterion
from squid.core.records.infrastructure.doors.range_analyzer import SubprocessRangeAnalyzer
from squid.core.records.models import DoorRangeRecomputeQueueItem, RecordRecomputeQueueItem, RecordVersionAlias
from squid.core.search.application import SearchQueryParser
from squid.core.search.infrastructure.compiler import compile_query
from squid.core.search.infrastructure.projection import SearchProjectionWorker
from squid.core.search.models import SearchDocument
from squid.core.versions.application.services import VersionService
from squid.core.versions.domain import VersionCorrection
from squid.core.versions.models import Version
from tests.support.build_edits import build_edit_session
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
        alias = await session.get(RecordVersionAlias, ("Java", "up_to_date"))
        assert alias is not None
        assert alias.version_id == current_id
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
        alias = await session.get(RecordVersionAlias, ("Java", "up_to_date"))
        assert alias is not None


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


async def test_moving_a_server_alias_preserves_the_original_release_record(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    sessions = migrated_session_factory
    factory = partial(SqlAlchemyUnitOfWork, sessions)
    async with build_edit_session(sessions) as session:
        account = Account()
        session.add(account)
        older = Version(edition="Java", major_version=42, minor_version=0, patch_number=0)
        newer = Version(edition="Java", major_version=42, minor_version=1, patch_number=0, breaks_compatibility=True)
        session.add_all((older, newer))
        await session.flush()
        for release, depth in ((older, 2), (newer, 3)):
            session.add(
                Door(
                    submitter_account_id=account.id,
                    submission_status=BuildStatus.APPROVED,
                    orientation="Door",
                    door_width=2,
                    door_height=2,
                    width=3,
                    height=3,
                    depth=depth,
                    normal_opening_time=10,
                    build_versions=[BuildVersion(version_id=release.id)],
                )
            )
        older_id, newer_id = older.id, newer.id

    async with factory() as uow:
        await uow.records.set_version_alias("Java", "example-server", older_id)
        await uow.records.set_version_alias("Java", "another-server", older_id)
        await uow.records.refresh_current_version()
        await uow.commit()
    async with factory() as uow:
        with pytest.raises(NotFoundError):
            await uow.records.set_version_alias("Bedrock", "example-server", older_id)
    with pytest.raises(ConflictError):
        await VersionService(uow_factory=factory).correct(
            older_id,
            VersionCorrection(edition="Bedrock"),
            context=ActingContext.direct(UserActor(account_id=account.id, is_bot_owner=True)),
        )

    service = RecordComputationService(uow_factory=factory)
    context = ActingContext.direct(AnonymousActor())
    await service.rebuild(kinds=(BuildKind.DOOR,), context=context)

    async def smallest(version: str) -> tuple[int, int | None, tuple[int, ...]]:
        async with factory() as uow:
            page = await uow.records.list_record_categories(
                filters=RecordListFilters(criteria=(RecordCriterion.SMALLEST,), version=version), page_size=20
            )
            assert page.total == 1
            ((record,),) = page.items
            return record.record_id, record.version_id, record.holder_build_ids

    original = await smallest("example-server")
    assert original == await smallest(str(older_id)) == await smallest("another-server")
    assert original[1] == older_id
    # The catalogue offers aliases with up_to_date first, then releases newest first.
    async with factory() as uow:
        java, _ = await uow.records.list_releases()
    older_release, newer_release = RecordRelease(older_id, 42, 0, 0), RecordRelease(newer_id, 42, 1, 0)
    assert java == RecordEditionReleases(
        "Java",
        (
            RecordReleaseAlias("up_to_date", newer_release),
            RecordReleaseAlias("another-server", older_release),
            RecordReleaseAlias("example-server", older_release),
        ),
        (newer_release, older_release),
    )
    current = await smallest("up_to_date")
    assert current[1] == newer_id
    assert current[2] != original[2]
    # Record pages offer a criterion's releases newest first, after all-time.
    async with factory() as uow:
        siblings = await uow.records.list_siblings(original[0])
        assert [s.version_id for s in siblings if s.criterion is RecordCriterion.SMALLEST] == [None, newer_id]
        (all_time,) = [s for s in siblings if s.criterion is RecordCriterion.SMALLEST and s.version_id is None]
        siblings = await uow.records.list_siblings(all_time.record_id)
        assert [s.version_id for s in siblings if s.criterion is RecordCriterion.SMALLEST] == [newer_id, older_id]

    async with sessions.begin() as session:
        worker = SearchProjectionWorker(session)
        while True:
            succeeded, failed = await worker.process_batch(context=ActingContext.worker("test-worker"))
            assert failed == 0
            if not succeeded:
                break

    async def indexed_matches(version: str) -> set[str]:
        query = SearchQueryParser().parse(f"record_version:{version} criterion:smallest")
        async with sessions() as session:
            return set(await session.scalars(select(SearchDocument.source_key).where(compile_query(query))))

    assert await indexed_matches("example-server") == {f"record:{original[0]}"}

    async with factory() as uow:
        await uow.records.set_version_alias("Java", "example-server", newer_id)
        await uow.records.set_version_alias("Java", "another-server", newer_id)
        await uow.commit()
    await service.rebuild(kinds=(BuildKind.DOOR,), context=context)

    assert await smallest("example-server") == await smallest(str(newer_id)) == current
    assert await smallest(str(older_id)) == original
    assert await indexed_matches("example-server") == {f"record:{current[0]}"}
    assert await indexed_matches(str(older_id)) == {f"record:{original[0]}"}
    async with factory() as uow:
        old_record = await uow.records.get_latest_record(original[0])
        assert old_record is not None
        assert old_record.retired_at is None
        assert old_record.release == "Java 42.0.0"
