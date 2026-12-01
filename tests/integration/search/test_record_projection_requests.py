"""Record changes queue each affected record once, by its ID."""

from dataclasses import dataclass
from functools import partial

import pytest
from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from whenever import Instant

from squid.core.accounts.models import Account
from squid.core.actors import ActingContext
from squid.core.builds.domain import BuildStatus
from squid.core.builds.models import DoorBuild, OtherBuild
from squid.core.persistence.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.records.application.services import RecordComputationService
from squid.core.records.domain import BuildKind, RecordCriterion, VersionScope
from squid.core.records.models import (
    ComputationRun,
    MaterializationSource,
    Record,
    RecordDefinition,
    RecordHolder,
    RecordResult,
    RulesRevision,
)
from squid.core.search.domain import SearchQuery, SearchRequest
from squid.core.search.infrastructure.coverage import missing_current_records
from squid.core.search.infrastructure.projection import SearchProjectionWorker
from squid.core.search.infrastructure.repository import PostgresSearchBackend
from squid.core.search.models import SearchDocument, SearchProjectionQueueItem
from squid.core.tags.domain import TagAuthority, TagModerationStatus, TagSemanticKind, TagValueType
from squid.core.tags.models import TagAssignment, TagDefinition
from tests.support.build_edits import build_edit_session


async def _refresh(sessions: async_sessionmaker[AsyncSession]) -> None:
    async with sessions.begin() as session:
        while True:
            succeeded, failed = await SearchProjectionWorker(session).process_batch(
                context=ActingContext.worker("test-worker")
            )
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
class HeldRecords:
    """Two indexed records whose results share one holder."""

    records: tuple[int, int]
    results: tuple[int, int]
    build_id: int

    def keys(self) -> set[tuple[str, str]]:
        return {(f"record:{record_id}", "upsert") for record_id in self.records}


@pytest.fixture
async def held(migrated_session_factory: async_sessionmaker[AsyncSession]) -> HeldRecords:
    async with build_edit_session(migrated_session_factory) as session:
        account = Account()
        session.add(account)
        await session.flush()
        build = OtherBuild(
            submitter_account_id=account.id,
            submission_status=BuildStatus.APPROVED,
            submission_time=Instant.now(),
            edited_time=Instant.now(),
        )
        rules = RulesRevision(rules_source_digest="record-requests", ranking_version="1", title_format_version="1")
        session.add_all([build, rules])
        await session.flush()
        run = ComputationRun(rules_revision_id=rules.id, build_kind=BuildKind.DOOR, input_generation=1)
        session.add(run)
        await session.flush()
        records: list[int] = []
        results: list[int] = []
        for key in ("door:door|2x2|t[]|Door:r[]:p[]", "door:door|3x3|t[]|Door:r[]:p[]"):
            record = Record(
                criterion=RecordCriterion.SMALLEST,
                build_kind=BuildKind.DOOR,
                version_scope=VersionScope.ALL_TIME,
                category_key=key,
            )
            session.add(record)
            await session.flush()
            definition = RecordDefinition(
                record_id=record.id,
                rules_revision_id=rules.id,
                first_line="Smallest",
                inline_name="Smallest",
                materialization_source=MaterializationSource.EAGER,
            )
            session.add(definition)
            await session.flush()
            result = RecordResult(record_id=record.id, run_id=run.id, definition_id=definition.id, fingerprint="")
            session.add(result)
            await session.flush()
            session.add(RecordHolder(result_id=result.id, build_id=build.id, rank=1, metric_snapshot={}, title="Door"))
            records.append(record.id)
            results.append(result.id)
    await _refresh(migrated_session_factory)
    return HeldRecords((records[0], records[1]), (results[0], results[1]), build.id)


async def _document_states(sessions: async_sessionmaker[AsyncSession]) -> dict[str, str | None]:
    async with sessions() as session:
        rows = await session.execute(
            select(SearchDocument.source_key, SearchDocument.status).where(SearchDocument.resource_kind == "record")
        )
        return dict(rows.tuples().all())


async def test_a_holder_change_queues_its_record(
    migrated_session_factory: async_sessionmaker[AsyncSession], held: HeldRecords
) -> None:
    async with migrated_session_factory.begin() as session:
        await session.execute(update(RecordHolder).where(RecordHolder.result_id == held.results[0]).values(rank=2))

    assert await _queued(migrated_session_factory) == {(f"record:{held.records[0]}", "upsert")}


async def test_a_bulk_delete_queues_each_record_once(
    migrated_session_factory: async_sessionmaker[AsyncSession], held: HeldRecords
) -> None:
    async with migrated_session_factory.begin() as session:
        # Holders go with their results; they must not queue anything of their own.
        await session.execute(delete(RecordResult).where(RecordResult.id.in_(held.results)))

    assert await _queued(migrated_session_factory) == held.keys()
    await _refresh(migrated_session_factory)
    # Neither record retired, so with no result neither is searchable.
    assert await _document_states(migrated_session_factory) == {}


async def test_a_retired_record_stays_searchable(
    migrated_session_factory: async_sessionmaker[AsyncSession], held: HeldRecords
) -> None:
    first, second = held.records
    async with migrated_session_factory.begin() as session:
        await session.execute(update(Record).where(Record.id == first).values(retired_at=Instant.now()))
        await session.execute(delete(RecordResult).where(RecordResult.id == held.results[0]))
    await _refresh(migrated_session_factory)

    assert await _document_states(migrated_session_factory) == {
        f"record:{first}": "retired",
        f"record:{second}": "current",
    }


async def test_recompute_bookkeeping_does_not_queue_records(
    migrated_session_factory: async_sessionmaker[AsyncSession], held: HeldRecords
) -> None:
    async with migrated_session_factory.begin() as session:
        await session.execute(update(Record).values(input_generation=func.coalesce(Record.input_generation, 0) + 1))

    assert await _queued(migrated_session_factory) == set()


async def test_records_follow_changes_to_their_holders_documents(
    migrated_session_factory: async_sessionmaker[AsyncSession], held: HeldRecords
) -> None:
    build_key = str(held.build_id)
    async with migrated_session_factory.begin() as session:
        await session.execute(select(func.upsert_search_projection_request("build", build_key, "upsert")))
    await _refresh(migrated_session_factory)
    async with migrated_session_factory() as session:
        refreshed = await session.scalar(
            select(SearchDocument.refreshed_at).where(
                SearchDocument.resource_kind == "record", SearchDocument.source_key == f"record:{held.records[0]}"
            )
        )
    async with migrated_session_factory.begin() as session:
        await session.execute(select(func.upsert_search_projection_request("build", build_key, "upsert")))
        await SearchProjectionWorker(session).process_batch(context=ActingContext.worker("test-worker"), limit=1)
    # The build did not change, so nothing that reads it was queued.
    assert await _queued(migrated_session_factory) == set()

    async with migrated_session_factory.begin() as session:
        await session.execute(
            update(SearchDocument)
            .where(SearchDocument.resource_kind == "build", SearchDocument.source_key == build_key)
            .values(title="Renamed Door")
        )
    assert await _queued(migrated_session_factory) == held.keys()
    await _refresh(migrated_session_factory)
    async with migrated_session_factory() as session:
        document = await session.scalar(
            select(SearchDocument).where(
                SearchDocument.resource_kind == "record", SearchDocument.source_key == f"record:{held.records[0]}"
            )
        )
    assert document is not None
    assert document.document_data["build_title"] == "Renamed Door"
    assert document.refreshed_at != refreshed


async def test_short_record_page_tracks_projection_coverage(
    migrated_session_factory: async_sessionmaker[AsyncSession], held: HeldRecords
) -> None:
    request = SearchRequest("", include_record_index_health=True)
    query = SearchQuery(None, "")
    async with migrated_session_factory.begin() as session:
        backend = PostgresSearchBackend(lambda: session)
        assert not (await backend.search(request, query)).records_indexing
        await session.execute(update(RecordHolder).where(RecordHolder.result_id == held.results[0]).values(rank=2))
        assert (await backend.search(request, query)).records_indexing
        await session.execute(delete(SearchDocument).where(SearchDocument.source_key == f"record:{held.records[0]}"))
        assert list(await session.scalars(missing_current_records)) == [held.results[0]]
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
        door = DoorBuild(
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

    computation = RecordComputationService(uow_factory=partial(SqlAlchemyUnitOfWork, sessions))
    context = ActingContext.worker("test-worker")
    await computation.process_queue(context=context)
    await _refresh(sessions)
    async with sessions() as session:
        record_id = (
            await session.scalars(
                select(Record.id).where(
                    Record.criterion == RecordCriterion.SMALLEST, Record.version_scope == VersionScope.ALL_TIME
                )
            )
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
    await computation.process_queue(context=context)
    await _refresh(sessions)
    await assert_titles("Woven Amber")
