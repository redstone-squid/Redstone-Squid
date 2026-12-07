"""Record changes queue each affected title once in each scope it is indexed in."""

from dataclasses import dataclass
from functools import partial

import anyio
import pytest
from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from squid.bootstrap.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.accounts.models import Account
from squid.core.actors import ActingContext, WorkerActor
from squid.core.builds.domain import BuildStatus
from squid.core.builds.models import BuildVersion, Door
from squid.core.records.application import RecordComputationService
from squid.core.records.domain import BuildKind, RecordCriterion
from squid.core.records.models import RecordDefinition, RecordVersionAlias
from squid.core.records.timeline_models import TimelineCurrent, TimelineTitle
from squid.core.search.application.parser import SearchQueryParser
from squid.core.search.domain import SearchQuery, SearchRequest
from squid.core.search.infrastructure.coverage import missing_current_records
from squid.core.search.infrastructure.projection import SearchProjectionWorker
from squid.core.search.infrastructure.repository import PostgresSearchBackend
from squid.core.search.models import SearchDocument, SearchProjectionQueueItem
from squid.core.tags.domain import TagAuthority, TagModerationStatus, TagSemanticKind, TagValueType
from squid.core.tags.models import TagAssignment, TagDefinition
from squid.core.versions.models import Version
from tests.support.build_edits import build_edit_session
from tests.support.database import TEST_WORKER


async def _refresh(sessions: async_sessionmaker[AsyncSession]) -> None:
    async with sessions.begin() as session:
        while True:
            succeeded, failed = await SearchProjectionWorker(session).process_batch()
            assert failed == 0
            if succeeded == 0:
                break


async def _queued(sessions: async_sessionmaker[AsyncSession]) -> set[tuple[str, str]]:
    async with sessions() as session:
        rows = await session.execute(
            select(SearchProjectionQueueItem.source_key, SearchProjectionQueueItem.action).where(
                SearchProjectionQueueItem.resource_kind == "record"
            )
        )
        return set(rows.tuples().all())


@dataclass(frozen=True)
class HeldTitles:
    """The titles one door holds, indexed at all-time and at the up-to-date release."""

    titles: tuple[int, ...]
    build_id: int
    older_id: int
    newer_id: int

    def requests(self, *titles: int) -> set[tuple[str, str]]:
        return {
            (f"record:{title}{scope}", "upsert")
            for title in titles or self.titles
            for scope in ("", f"@{self.newer_id}")
        }


@pytest.fixture
async def held(migrated_session_factory: async_sessionmaker[AsyncSession]) -> HeldTitles:
    sessions = migrated_session_factory
    factory = partial(SqlAlchemyUnitOfWork, sessions, TEST_WORKER)
    async with build_edit_session(sessions) as session:
        account = Account()
        older = Version(edition="Java", major_version=42, minor_version=0, patch_number=0)
        newer = Version(edition="Java", major_version=42, minor_version=1, patch_number=0)
        session.add_all([account, older, newer])
        await session.flush()
        door = Door(
            submitter_account_id=account.id,
            submission_status=BuildStatus.APPROVED,
            orientation="Door",
            door_width=2,
            door_height=2,
            width=3,
            height=3,
            depth=2,
            normal_opening_time=10,
            build_versions=[BuildVersion(version_id=older.id), BuildVersion(version_id=newer.id)],
        )
        session.add(door)
        await session.flush()
        build_id, older_id, newer_id = door.id, older.id, newer.id
    async with factory() as uow:
        await uow.record_settings.refresh_current_version()
        await uow.commit()
    await RecordComputationService(
        uow_factory=factory, actor=WorkerActor(worker_name="test-worker"), compute_limiter=anyio.CapacityLimiter(1)
    ).rebuild(kinds=(BuildKind.DOOR,))
    await _refresh(sessions)
    async with sessions() as session:
        titles = tuple(sorted((await session.scalars(select(TimelineCurrent.title_id).distinct())).all()))
    assert titles
    return HeldTitles(titles, build_id, older_id, newer_id)


async def _document_states(sessions: async_sessionmaker[AsyncSession]) -> dict[str, str | None]:
    async with sessions() as session:
        rows = await session.execute(
            select(SearchDocument.source_key, SearchDocument.status).where(SearchDocument.resource_kind == "record")
        )
        return dict(rows.tuples().all())


async def test_titles_are_indexed_at_all_time_and_each_alias_target(
    migrated_session_factory: async_sessionmaker[AsyncSession], held: HeldTitles
) -> None:
    # The older release has standings too, but no alias names it.
    assert await _document_states(migrated_session_factory) == dict.fromkeys(
        (key for key, _ in held.requests()), "current"
    )
    request = SearchRequest("version_scope:up_to_date", page_size=50)
    async with migrated_session_factory() as session:
        backend = PostgresSearchBackend(lambda: session)
        page = await backend.search(request, SearchQueryParser().parse(request.query))
    assert {hit.source_id for hit in page.hits} == {f"record:{title}@{held.newer_id}" for title in held.titles}


async def test_a_standing_change_queues_its_title_in_every_scope(
    migrated_session_factory: async_sessionmaker[AsyncSession], held: HeldTitles
) -> None:
    first = held.titles[0]
    async with migrated_session_factory.begin() as session:
        await session.execute(
            update(TimelineCurrent).where(TimelineCurrent.title_id == first).values(releases=TimelineCurrent.releases)
        )

    assert await _queued(migrated_session_factory) == held.requests(first)


async def test_retired_titles_stay_searchable(
    migrated_session_factory: async_sessionmaker[AsyncSession], held: HeldTitles
) -> None:
    async with build_edit_session(migrated_session_factory) as session:
        door = await session.get(Door, held.build_id)
        assert door is not None
        door.submission_status = BuildStatus.PENDING
    await RecordComputationService(
        uow_factory=partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER),
        actor=WorkerActor(worker_name="test-worker"),
        compute_limiter=anyio.CapacityLimiter(1),
    ).rebuild(kinds=(BuildKind.DOOR,))
    await _refresh(migrated_session_factory)

    assert await _document_states(migrated_session_factory) == dict.fromkeys(
        (key for key, _ in held.requests()), "retired"
    )


async def test_moving_an_alias_queues_its_old_and_new_targets(
    migrated_session_factory: async_sessionmaker[AsyncSession], held: HeldTitles
) -> None:
    async with migrated_session_factory.begin() as session:
        await session.execute(
            update(RecordVersionAlias)
            .where(RecordVersionAlias.edition == "Java", RecordVersionAlias.name == "up_to_date")
            .values(version_id=held.older_id)
        )
    assert await _queued(migrated_session_factory) == {
        (f"record:{title}@{version}", "upsert") for title in held.titles for version in (held.older_id, held.newer_id)
    }
    await _refresh(migrated_session_factory)

    assert set(await _document_states(migrated_session_factory)) == {
        f"record:{title}{scope}" for title in held.titles for scope in ("", f"@{held.older_id}")
    }


async def test_an_unchanged_rebuild_does_not_queue_records(
    migrated_session_factory: async_sessionmaker[AsyncSession], held: HeldTitles
) -> None:
    factory = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)
    await RecordComputationService(
        uow_factory=factory, actor=WorkerActor(worker_name="test-worker"), compute_limiter=anyio.CapacityLimiter(1)
    ).rebuild(kinds=(BuildKind.DOOR,))

    assert await _queued(migrated_session_factory) == set()


async def test_records_follow_changes_to_their_holders_documents(
    migrated_session_factory: async_sessionmaker[AsyncSession], held: HeldTitles
) -> None:
    build_key = str(held.build_id)
    key = f"record:{held.titles[0]}"
    async with migrated_session_factory.begin() as session:
        await session.execute(select(func.upsert_search_projection_request("build", build_key, "upsert")))
        await SearchProjectionWorker(session).process_batch(limit=1)
    # The build did not change, so nothing that reads it was queued.
    assert await _queued(migrated_session_factory) == set()

    async with migrated_session_factory.begin() as session:
        await session.execute(
            update(SearchDocument)
            .where(SearchDocument.resource_kind == "build", SearchDocument.source_key == build_key)
            .values(title="Renamed Door")
        )
    assert await _queued(migrated_session_factory) == held.requests()
    await _refresh(migrated_session_factory)
    async with migrated_session_factory() as session:
        document = await session.scalar(
            select(SearchDocument).where(SearchDocument.resource_kind == "record", SearchDocument.source_key == key)
        )
    assert document is not None
    assert document.document_data["build_title"] == "Renamed Door"


async def test_short_record_page_tracks_projection_coverage(
    migrated_session_factory: async_sessionmaker[AsyncSession], held: HeldTitles
) -> None:
    request = SearchRequest("", include_record_index_health=True, page_size=50)
    query = SearchQuery(None, "")
    key = f"record:{held.titles[0]}@{held.newer_id}"
    async with migrated_session_factory.begin() as session:
        backend = PostgresSearchBackend(lambda: session)
        assert not (await backend.search(request, query)).records_indexing
        await session.execute(delete(SearchDocument).where(SearchDocument.source_key == key))
        assert list(await session.scalars(missing_current_records)) == [key]
        assert (await backend.search(request, query)).records_indexing
    async with migrated_session_factory.begin() as session:
        await session.execute(select(func.enqueue_title_search([held.titles[0]])))
    await _refresh(migrated_session_factory)
    async with migrated_session_factory() as session:
        assert not (await PostgresSearchBackend(lambda: session).search(request, query)).records_indexing


async def test_title_rank_refreshes_the_existing_record_and_build_documents(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    sessions = migrated_session_factory
    async with build_edit_session(sessions) as session:
        account = Account()
        session.add(account)
        await session.flush()
        patterns = [
            TagDefinition(
                stable_key=name.lower(),
                display_name=name,
                authority=TagAuthority.OFFICIAL,
                semantic_kind=TagSemanticKind.PATTERN,
                value_type=TagValueType.NONE,
                moderation_status=TagModerationStatus.APPROVED,
            )
            for name in ("Amber", "Woven")
        ]
        door = Door(
            submitter_account_id=account.id,
            submission_status=BuildStatus.APPROVED,
            door_width=2,
            door_height=2,
            width=3,
            height=3,
            depth=2,
            orientation="Door",
            tags=[TagAssignment(pattern) for pattern in patterns],
        )
        session.add_all([*patterns, door])
        await session.flush()
        woven_id = patterns[1].id
        build_id = door.id

    computation = partial(
        RecordComputationService,
        uow_factory=partial(SqlAlchemyUnitOfWork, sessions, TEST_WORKER),
        compute_limiter=anyio.CapacityLimiter(1),
    )
    context = ActingContext.worker("test-worker")
    await computation(actor=context.effective).process_queue()
    await _refresh(sessions)
    async with sessions() as session:
        record_id = (
            await session.scalars(select(TimelineTitle.id).where(TimelineTitle.base_title == RecordCriterion.SMALLEST))
        ).one()

    async def assert_titles(expected: str) -> None:
        async with sessions() as session:
            heading = await session.scalar(
                select(RecordDefinition.inline_name).where(RecordDefinition.record_id == record_id)
            )
            assert heading == f"Smallest 2x2 {expected} Door"
            for kind, key, title in (
                ("build", str(build_id), f"2x2 {expected} Door"),
                ("record", f"record:{record_id}", heading),
            ):
                assert (
                    await session.scalar(
                        select(SearchDocument.title).where(
                            SearchDocument.resource_kind == kind, SearchDocument.source_key == key
                        )
                    )
                    == title
                )

    await assert_titles("Amber Woven")
    async with sessions.begin() as session:
        await session.execute(update(TagDefinition).where(TagDefinition.id == woven_id).values(title_rank=0))
    await computation(actor=context.effective).process_queue()
    await _refresh(sessions)
    await assert_titles("Woven Amber")
