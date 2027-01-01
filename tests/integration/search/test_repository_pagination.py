"""Search ranking and offset pagination against live PostgreSQL.

Documents can have several values for a sort field. The SQL join must still count and page
each document once.
"""

from collections.abc import AsyncGenerator
from decimal import Decimal
from functools import partial

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from squid.bootstrap.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.persistence.base import Base
from squid.core.search.application import DEFAULT_FIELD_REGISTRY, SearchQueryParser
from squid.core.search.application.results import BuildSearchHit
from squid.core.search.domain import (
    FieldValue,
    SearchMode,
    SearchRequest,
    SearchScope,
    SearchSort,
    SortDirection,
)
from squid.core.search.infrastructure import results
from squid.core.search.infrastructure.documents import SearchProjection
from squid.core.search.infrastructure.projection import SearchProjectionRepository
from squid.core.search.infrastructure.repository import PostgresSearchBackend
from squid.core.unit_of_work import UnitOfWorkFactory
from tests.support.database import TEST_WORKER
from tests.support.unit_of_work import transact

pytestmark = pytest.mark.asyncio

_TABLES = [
    Base.metadata.tables[name]
    for name in (
        "search_documents",
        "search_document_contents",
        "search_values",
        "search_terms",
        "search_embedding_queue",
    )
]


@pytest.fixture
async def search_tables(async_engine: AsyncEngine) -> AsyncGenerator[None]:
    async with async_engine.begin() as connection:
        await connection.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        await connection.execute(text("CREATE EXTENSION IF NOT EXISTS pg_trgm"))
        await connection.execute(text("CREATE EXTENSION IF NOT EXISTS fuzzystrmatch"))
        await connection.run_sync(Base.metadata.create_all, tables=_TABLES)
    try:
        yield
    finally:
        async with async_engine.begin() as connection:
            await connection.run_sync(Base.metadata.drop_all, tables=list(reversed(_TABLES)))


async def _index(
    session: AsyncSession,
    kind: str,
    key: str,
    title: str,
    *,
    status: str | None = None,
    values: tuple[FieldValue, ...] = (),
    data: dict[str, object] | None = None,
) -> None:
    await SearchProjectionRepository(session).replace(
        SearchProjection(
            kind,
            key,
            title,
            status=status,
            document_data=data or ({"base_title": "first", "version_scope": "all_time"} if kind == "record" else {}),
            values=(FieldValue("title", title), *values),
        )
    )


async def seed_builds(
    session_factory: async_sessionmaker[AsyncSession],
    titles: list[str],
    *,
    widths: dict[str, list[int]] | None = None,
) -> None:
    """Index one build document per title, with optional `width` values."""
    async with session_factory.begin() as session:
        for index, title in enumerate(titles):
            widths_of = (widths or {}).get(title, [])
            await _index(
                session,
                "build",
                str(index + 1),
                title,
                status="approved",
                values=(
                    FieldValue("status", "approved"),
                    *(FieldValue("width", Decimal(width)) for width in widths_of),
                ),
            )


async def seed_grouped_records(session_factory: async_sessionmaker[AsyncSession]) -> None:
    await seed_builds(session_factory, ["Alpha door", "Bravo door", "Charlie door", "Pending door"])
    async with session_factory.begin() as session:
        await session.execute(text("UPDATE search_documents SET status = 'pending' WHERE source_key = '4'"))
        for result_id, title, criterion, holders, width in (
            (101, "Smallest door", "smallest", [1, 2, 4], 2),
            (102, "Fastest door", "fastest", [1], 9),
            (103, "Pending holder door", "first", [4], 1),
            (104, "Holderless door", "first", [], 1),
            (105, "First narrow door", "first", [2], 1),
        ):
            await _index(
                session,
                "record",
                f"record:{result_id}",
                title,
                status="current",
                data={
                    "holder_build_ids": holders,
                    "base_title": criterion,
                    "version_scope": "all_time",
                    "metric": {"volume": 24},
                    "holder_metrics": {str(holder): {"volume": 20 + width} for holder in holders},
                },
                values=(
                    FieldValue("width", Decimal(width)),
                    FieldValue("base_title", criterion),
                    *(FieldValue("holder", str(holder), holder) for holder in holders),
                ),
            )
        await _index(session, "pattern", "tag:1", "Door pattern")


@pytest.mark.parametrize(("query", "scope", "expected"), [("", SearchScope.RECORDS, 2), ("door", SearchScope.ALL, 4)])
async def test_grouping_precedes_pagination_and_keeps_all_visible_holders(
    search_tables: None,
    async_session_factory: async_sessionmaker[AsyncSession],
    query: str,
    scope: SearchScope,
    expected: int,
) -> None:
    await seed_grouped_records(async_session_factory)
    backend = partial(SqlAlchemyUnitOfWork, async_session_factory, TEST_WORKER)
    hits = []
    for offset in range(expected + 1):
        page = await search(backend, SearchRequest(query, scope=scope, group_by_build=True, page_size=1, offset=offset))
        assert page.total == expected
        hits.extend(page.hits)
    assert len(hits) == expected
    assert len({(hit.resource_kind, hit.source_id) for hit in hits}) == expected
    builds = {hit.source_id: hit for hit in hits if isinstance(hit, BuildSearchHit)}
    assert "4" not in builds
    assert {record.source_id for record in builds["1"].records} == {"record:101", "record:102"}
    assert builds["2"].records[0].holder_build_ids == (1, 2)
    assert builds["2"].records[0].metrics["volume"].value == 22
    if scope is SearchScope.ALL:
        assert {(source.resource_kind, source.source_id) for source in builds["1"].matches} == {
            ("build", "1"),
            ("record", "record:101"),
            ("record", "record:102"),
        }
    if scope is SearchScope.BUILDS:
        assert all(not record.matched for record in builds["1"].records)
    if query:
        assert any(source.branches for hit in hits if isinstance(hit, BuildSearchHit) for source in hit.matches)


async def test_a_broad_filter_counts_only_a_bound_past_the_page(
    search_tables: None,
    async_session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(results, "COUNT_AHEAD", 2)
    await seed_builds(async_session_factory, ["Alpha", "Bravo", "Charlie", "Delta", "Echo"])
    backend = partial(SqlAlchemyUnitOfWork, async_session_factory, TEST_WORKER)

    first = await search(backend, SearchRequest("", scope=SearchScope.BUILDS, page_size=1))
    last = await search(backend, SearchRequest("", scope=SearchScope.BUILDS, page_size=1, offset=3))

    assert (first.total, first.total_is_bounded) == (2, True)
    assert (last.total, last.total_is_bounded) == (5, False)


@pytest.mark.parametrize(("direction", "first"), [(SortDirection.ASCENDING, "2"), (SortDirection.DESCENDING, "1")])
async def test_grouped_sort_aggregates_record_values_before_paging(
    search_tables: None,
    async_session_factory: async_sessionmaker[AsyncSession],
    direction: SortDirection,
    first: str,
) -> None:
    await seed_grouped_records(async_session_factory)
    backend = partial(SqlAlchemyUnitOfWork, async_session_factory, TEST_WORKER)
    page = await search(
        backend,
        SearchRequest(
            "",
            scope=SearchScope.RECORDS,
            group_by_build=True,
            page_size=1,
            sort=SearchSort("width", direction),
        ),
    )
    assert page.total == 2
    assert page.hits[0].source_id == first
    assert isinstance(page.hits[0], BuildSearchHit)
    assert len(page.hits[0].records) == 2


async def test_grouped_visibility_applies_to_each_holder_and_supports_an_empty_set(
    search_tables: None,
    async_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await seed_grouped_records(async_session_factory)
    backend = partial(SqlAlchemyUnitOfWork, async_session_factory, TEST_WORKER)
    page = await search(backend, SearchRequest("", group_by_build=True, visible_statuses=frozenset({"pending"})))
    assert page.total == 1
    hit = page.hits[0]
    assert isinstance(hit, BuildSearchHit)
    assert hit.source_id == "4"
    assert all(record.holder_build_ids == (4,) for record in hit.records)
    empty = await search(backend, SearchRequest("", group_by_build=True, visible_statuses=frozenset()))
    assert empty.total == 0
    assert empty.hits == ()


def request(query: str, *, offset: int = 0, page_size: int = 2, sort: SearchSort | None = None) -> SearchRequest:
    return SearchRequest(
        query=query,
        scope=SearchScope.BUILDS,
        mode=SearchMode.LEXICAL,
        page_size=page_size,
        offset=offset,
        sort=sort,
        visible_statuses=frozenset({"approved"}),
    )


async def search(
    backend: UnitOfWorkFactory[SqlAlchemyUnitOfWork],
    search_request: SearchRequest,
):
    return await transact(
        backend,
        lambda uow: uow.search.search(
            search_request,
            SearchQueryParser().parse(search_request.query),
            sort_field=DEFAULT_FIELD_REGISTRY.resolve(search_request.sort.field) if search_request.sort else None,
        ),
    )


async def test_ranked_offsets_are_stable_across_requests(
    search_tables: None,
    async_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await seed_builds(async_session_factory, ["Piston door", "Piston trapdoor", "Piston hipster door"])
    backend = partial(SqlAlchemyUnitOfWork, async_session_factory, TEST_WORKER)

    whole = await search(backend, request("piston", page_size=3))
    first = await search(backend, request("piston"))
    second = await search(backend, request("piston", offset=2))

    assert [(hit.title if hit.resource_kind == "metadata" else hit.catalogue_name.inline) for hit in whole.hits] == [
        *((hit.title if hit.resource_kind == "metadata" else hit.catalogue_name.inline) for hit in first.hits),
        *((hit.title if hit.resource_kind == "metadata" else hit.catalogue_name.inline) for hit in second.hits),
    ]
    assert first.total == whole.total == 3


async def test_ranked_matches_preserve_spelling_and_field_evidence(
    search_tables: None,
    async_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with async_session_factory.begin() as session:
        # Insert the lowest-ranked matches first so ID order cannot make the test pass.
        await _index(session, "build", "1", "Pistom", status="approved")
        await _index(
            session,
            "build",
            "2",
            "Flush door",
            status="approved",
            values=(FieldValue("description", "An exposed piston controls the door"),),
        )
        await _index(session, "build", "3", "Piston door", status="approved")
        await _index(session, "build", "4", "Piston", status="approved")
        await _index(session, "build", "5", "Redstone clock", status="approved")
    backend = partial(SqlAlchemyUnitOfWork, async_session_factory, TEST_WORKER)

    page = await search(backend, request("piston", page_size=10))

    assert page.total == 4
    assert [hit.source_id for hit in page.hits] == ["4", "3", "2", "1"]
    (correction,) = page.hits[-1].evidence.matches
    assert (correction.text, correction.query_term, correction.method) == ("Pistom", "piston", "fuzzy")

    quoted = await search(backend, request('"piston"', page_size=10))

    assert [hit.source_id for hit in quoted.hits] == ["4", "3", "2"]

    async with async_session_factory.begin() as session:
        await _index(
            session,
            "build",
            "6",
            "3x3 Hipster",
            status="approved",
            values=(
                FieldValue("title", "3x3无缝活塞门", locale="zh-CN"),
                FieldValue("creator", "Luminos"),
                FieldValue("description", "Uses a double extender and semihipster wiring."),
            ),
        )
    mixed = await search(backend, request("lumino 3x3 活塞门 missingword"))
    (hit,) = mixed.hits
    assert hit.source_id == "6"
    assert {(m.query_term, m.method, m.locale) for m in hit.evidence.matches} >= {
        ("lumino", "prefix", None),
        ("活塞门", "substring", "zh-CN"),
    }
    assert hit.evidence.highlight("3x3无缝活塞门", "title").spans == ((0, 3), (5, 8))
    assert not (await search(backend, request("lumino 3x3 活塞门 AND missingword"))).hits
    for query, method in (("doubleextender", "split"), ("semi hipster", "joined")):
        (compound,) = (await search(backend, request(query))).hits
        assert any(match.method == method for match in compound.evidence.matches)


async def test_a_searched_build_id_leads_its_text_matches(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with migrated_session_factory.begin() as session:
        await _index(session, "build", "1", "42", status="approved")
        await _index(session, "build", "42", "Piston door", status="approved")
        await _index(session, "build", "43", "Pending door", status="pending")
    backend = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)

    async def found(query: str) -> list[str]:
        return [hit.source_id for hit in (await search(backend, request(query))).hits]

    assert await found("#42") == ["42", "1"]
    assert await found('"42"') == ["1"]
    assert await found("43") == []

    # Build listings order the same matches with SQL instead of a ranked pool.
    async with migrated_session_factory() as session:
        listing = PostgresSearchBackend(lambda: session)
        score = await listing.match_score(request("42"))
        assert score is not None
        keys = (await listing.matching_keys(request("42"))).order_by(score.desc())
        assert (await session.scalars(keys)).all() == ["42", "1"]


async def test_width_histogram_counts_each_matching_document_once_per_bin(
    search_tables: None,
    async_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    await seed_builds(async_session_factory, ["A", "B", "C", "Unknown"], widths={"A": [1, 2], "B": [1], "C": [40]})
    request = SearchRequest("", scope=SearchScope.BUILDS, page_size=1)
    query = SearchQueryParser(DEFAULT_FIELD_REGISTRY, scope=request.scope).parse(request.query)
    async with SqlAlchemyUnitOfWork(async_session_factory, TEST_WORKER) as uow:
        assert await uow.search.histogram(request, query, "width") == [(1, 3, 2), (39, 41, 1)]
