"""Current records follow the latest Java release in the catalogue."""

from functools import partial

import anyio
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from squid.bootstrap.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.accounts.models import Account
from squid.core.actors import ActingContext, AnonymousActor, UserActor
from squid.core.builds.domain import BuildStatus
from squid.core.builds.domain.models import BuildKind
from squid.core.builds.models import BuildVersion, Door
from squid.core.errors import ConflictError, NotFoundError
from squid.core.events.models import DomainEvent
from squid.core.notifications.domain import NotificationMessage, SubscriptionKind
from squid.core.notifications.models import InboxNotification, NotificationProfile, NotificationSubscription
from squid.core.records.application import RecordComputationService
from squid.core.records.application.computation.batch import ComputationBatch
from squid.core.records.application.read_models import RecordEditionReleases, RecordListFilters, RecordReleaseAlias
from squid.core.records.domain import RecordCriterion
from squid.core.records.domain.categories import CategoryIdentity, DoorShape
from squid.core.records.domain.models import RECORD_KINDS, RecordRelease
from squid.core.records.models import RecordRecomputeQueueItem, RecordVersionAlias
from squid.core.records.timeline_models import Record
from squid.core.search.application import SearchQueryParser
from squid.core.search.infrastructure.compiler import compile_query
from squid.core.search.infrastructure.projection import SearchProjectionWorker
from squid.core.search.models import SearchDocument
from squid.core.versions.application.services import VersionService
from squid.core.versions.domain import VersionCorrection
from squid.core.versions.models import Version
from tests.support.build_edits import build_edit_session
from tests.support.database import TEST_WORKER
from tests.support.releases import declared


async def test_pin_invalidates_every_kind_and_is_not_changed_by_fixed_publications(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    sessions = migrated_session_factory
    factory = partial(SqlAlchemyUnitOfWork, sessions, TEST_WORKER)
    async with sessions.begin() as session:
        current = Version(edition="Java", label="1.21.0", sort_order=102100)
        other = Version(edition="Java", label="1.20.0", sort_order=102000)
        session.add_all((current, other, Version(edition="Bedrock", label="30.0.0", sort_order=3000000)))
        await session.flush()
        current_id, other_id = current.id, other.id

    async with factory() as uow:
        await uow.record_settings.activate_rules()
        revision = await uow.record_settings.active_rules_revision_id(BuildKind.DOOR)
        await uow.record_settings.refresh_current_version()
        leases = [await uow.record_queue.claim(limit=10)]
        await uow.commit()
    async with sessions() as session:
        alias = await session.get(RecordVersionAlias, ("Java", "up_to_date"))
        assert alias is not None
        assert alias.version_id == current_id
        kinds = set((await session.scalars(select(RecordRecomputeQueueItem.build_kind))).all())
        assert kinds == set(RECORD_KINDS)

    async with factory() as uow:
        leases.extend([await uow.record_queue.claim(limit=10) for _ in range(len(RECORD_KINDS) - 1)])
        await uow.commit()
    assert {lease.kind for lease in leases} == set(RECORD_KINDS)
    async with factory() as uow:
        await uow.record_settings.refresh_current_version()
        category = CategoryIdentity(DoorShape("2x2", "Door"))
        await uow.record_publication.publish(
            ComputationBatch(revision, BuildKind.DOOR, 0, frozenset({(other_id, category)}), ())
        )
        await uow.commit()
    async with factory() as uow:
        assert await uow.record_settings.active_current_version_id() == current_id
        for lease in leases:
            await uow.record_queue.complete(lease)
        await uow.commit()
    async with sessions() as session:
        assert (await session.scalars(select(RecordRecomputeQueueItem))).all() == []
        alias = await session.get(RecordVersionAlias, ("Java", "up_to_date"))
        assert alias is not None


async def test_moving_a_server_alias_keeps_the_original_release_result(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    sessions = migrated_session_factory
    factory = partial(SqlAlchemyUnitOfWork, sessions, TEST_WORKER)
    async with build_edit_session(sessions) as session:
        account = Account()
        session.add(account)
        older = Version(edition="Java", label="42.0.0", sort_order=4200000)
        newer = Version(edition="Java", label="42.1.0", sort_order=4200100, breaks_compatibility=True)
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
                    version_spec_json=declared(release.name),
                )
            )
        older_id, newer_id = older.id, newer.id

    async with factory() as uow:
        await uow.record_settings.set_version_alias("Java", "example-server", older_id)
        await uow.record_settings.set_version_alias("Java", "another-server", older_id)
        await uow.record_settings.refresh_current_version()
        await uow.commit()
    async with factory() as uow:
        with pytest.raises(NotFoundError):
            await uow.record_settings.set_version_alias("Bedrock", "example-server", older_id)
    with pytest.raises(ConflictError):
        await VersionService(uow_factory=factory, actor=UserActor(account_id=account.id, is_bot_owner=True)).correct(
            older_id, VersionCorrection(edition="Bedrock")
        )

    service = partial(RecordComputationService, uow_factory=factory, compute_limiter=anyio.CapacityLimiter(1))
    context = ActingContext.direct(AnonymousActor())
    await service(actor=context.effective).rebuild(kinds=(BuildKind.DOOR,))

    async def smallest(version: str) -> tuple[int, int | None, tuple[int, ...]]:
        async with factory() as uow:
            page = await uow.record_queries.list_published_records(
                filters=RecordListFilters(criteria=(RecordCriterion.SMALLEST,), version=version), page_size=20
            )
            assert page.total == 1
            (record,) = page.items
            return record.record.record_id, record.record.version_id, record.record.holder_build_ids

    original = await smallest("example-server")
    assert original == await smallest(str(older_id)) == await smallest("another-server")
    assert original[1] == older_id
    # The catalogue offers aliases with up_to_date first, then releases newest first.
    async with factory() as uow:
        java, _ = await uow.record_queries.list_releases()
    older_release, newer_release = RecordRelease(older_id, 42, 0, 0), RecordRelease(newer_id, 42, 1, 0)
    assert java == RecordEditionReleases(
        "Java",
        (
            RecordReleaseAlias("up_to_date", newer_release),
            RecordReleaseAlias("another-server", older_release),
            RecordReleaseAlias("example-server", older_release),
        ),
        (newer_release, older_release),
        ("all_time", "up_to_date", "42.1.0", "another-server", "42.0.0", "example-server"),
    )
    current = await smallest("up_to_date")
    assert current[1] == newer_id
    assert current[2] != original[2]

    async def index() -> None:
        async with sessions.begin() as session:
            worker = SearchProjectionWorker(session)
            while True:
                succeeded, failed = await worker.process_batch()
                assert failed == 0
                if not succeeded:
                    break

    await index()

    async def indexed_matches(version: str) -> set[str]:
        query = SearchQueryParser().parse(f"record_version:{version} criterion:smallest")
        async with sessions() as session:
            return set(await session.scalars(select(SearchDocument.source_key).where(compile_query(query))))

    # The all-time holder is the same at this release, so one document covers both.
    assert await indexed_matches("example-server") == {f"record:{original[0]}"}

    async with sessions.begin() as session:
        session.add(NotificationProfile(account_id=account.id, web_enabled=True))
        for record_id in (await session.scalars(select(Record.id))).all():
            session.add(
                NotificationSubscription(
                    account_id=account.id,
                    kind=SubscriptionKind.RECORD,
                    record_id=record_id,
                    record_scope="example-server",
                )
            )

    async with factory() as uow:
        await uow.record_settings.set_version_alias("Java", "example-server", newer_id)
        await uow.record_settings.set_version_alias("Java", "another-server", newer_id)
        await uow.commit()
    await service(actor=context.effective).rebuild(kinds=(BuildKind.DOOR,))
    await index()

    assert await smallest("example-server") == await smallest(str(newer_id)) == current
    assert await smallest(str(older_id)) == original
    assert await indexed_matches("example-server") == {f"record:{current[0]}@{newer_id}"}
    # Releases no alias targets are reached by browsing, not search.
    assert await indexed_matches(str(older_id)) == set()

    await service(actor=TEST_WORKER.effective).process_queue()
    async with sessions() as session:
        events = (
            await session.scalars(select(DomainEvent).where(DomainEvent.event_type == "record_alias.changed"))
        ).all()
        assert len(events) == 2
    async with factory() as uow:
        for event in events:
            await uow.notifications.materialize(event)
            await uow.notifications.materialize(event)
        await uow.commit()
    async with sessions() as session:
        (digest,) = (
            await session.scalars(select(InboxNotification).where(InboxNotification.account_id == account.id))
        ).all()
        message = NotificationMessage.from_payload(digest.kind, digest.payload)
        assert message.transition is not None
        assert message.transition.alias == "example-server"
        assert len(message.records) > 1
        assert {record.version_id for record in message.records} == {newer_id}
