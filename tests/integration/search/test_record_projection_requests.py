"""Record changes queue each affected title once in each scope it is indexed in."""

from dataclasses import dataclass
from functools import partial

import anyio
import pytest
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from squid.bootstrap.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.accounts.models import Account
from squid.core.actors import WorkerActor
from squid.core.builds.domain import BuildStatus
from squid.core.builds.domain.models import BuildKind
from squid.core.builds.models import BuildVersion, Door
from squid.core.records.application import RecordComputationService
from squid.core.records.timeline_models import TimelineCurrent
from squid.core.search.application.parser import SearchQueryParser
from squid.core.search.application.results import RecordSearchHit
from squid.core.search.domain import SearchRequest
from squid.core.search.infrastructure.projection import SearchProjectionWorker
from squid.core.search.infrastructure.repository import PostgresSearchBackend
from squid.core.search.models import SearchDocument, SearchDocumentContent, SearchProjectionQueueItem
from squid.core.versions.models import Version
from tests.support.build_edits import build_edit_session
from tests.support.database import TEST_WORKER
from tests.support.releases import declared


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
        return set(rows.all())


@dataclass(frozen=True)
class HeldTitles:
    """The titles one door holds, both at all-time and at the up-to-date release."""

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
        older = Version(edition="Java", label="42.0.0", sort_order=4200000)
        newer = Version(edition="Java", label="42.1.0", sort_order=4200100)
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
            release_declaration=declared(older.name, newer.name),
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
        titles = tuple(sorted((await session.scalars(select(TimelineCurrent.record_id).distinct())).all()))
    assert titles
    return HeldTitles(titles, build_id, older_id, newer_id)


async def _document_states(sessions: async_sessionmaker[AsyncSession]) -> dict[str, str | None]:
    async with sessions() as session:
        rows = await session.execute(
            select(SearchDocument.source_key, SearchDocument.status).where(SearchDocument.resource_kind == "record")
        )
        return dict(rows.all())


async def test_a_release_with_the_all_time_result_shares_its_document(
    migrated_session_factory: async_sessionmaker[AsyncSession], held: HeldTitles
) -> None:
    keys = {f"record:{title}" for title in held.titles}
    assert await _document_states(migrated_session_factory) == dict.fromkeys(keys, "current")
    request = SearchRequest("version_scope:up_to_date", page_size=50)
    async with migrated_session_factory() as session:
        backend = PostgresSearchBackend(lambda: session)
        page = await backend.search(request, SearchQueryParser().parse(request.query))
    assert {hit.source_id for hit in page.hits} == keys
    assert all(
        isinstance(hit, RecordSearchHit) and hit.release and hit.release.version_id == held.newer_id
        for hit in page.hits
    )
    assert all(any(m.text == "up_to_date" for m in hit.evidence.matches) for hit in page.hits)


async def test_a_result_change_queues_its_title_in_every_scope(
    migrated_session_factory: async_sessionmaker[AsyncSession], held: HeldTitles
) -> None:
    first = held.titles[0]
    async with migrated_session_factory.begin() as session:
        await session.execute(
            update(TimelineCurrent).where(TimelineCurrent.record_id == first).values(releases=TimelineCurrent.releases)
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
            update(SearchDocumentContent)
            .where(
                SearchDocumentContent.document_id == SearchDocument.id,
                SearchDocument.resource_kind == "build",
                SearchDocument.source_key == build_key,
            )
            .values(title="Renamed Door")
        )
    assert await _queued(migrated_session_factory) == held.requests()
    await _refresh(migrated_session_factory)
    async with migrated_session_factory() as session:
        data = await session.scalar(
            select(SearchDocumentContent.document_data)
            .join(SearchDocument, SearchDocument.id == SearchDocumentContent.document_id)
            .where(SearchDocument.resource_kind == "record", SearchDocument.source_key == key)
        )
    assert data is not None
    assert data["build_title"] == "Renamed Door"
