"""Record searches rank category headings and return each title's current holders."""

from dataclasses import replace
from decimal import Decimal
from functools import partial

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from squid.bootstrap.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.catalogue.domain.titles import CatalogueName, FormalHeading
from squid.core.records.domain.categories import CategoryIdentity, DoorShape
from squid.core.records.timeline_models import TimelineTitle
from squid.core.search.application import SearchService
from squid.core.search.application.results import BuildSearchHit, RecordSearchHit
from squid.core.search.domain import FieldValue, RecordReference, SearchRequest, SearchScope
from squid.core.search.infrastructure.documents import SearchProjection
from squid.core.search.infrastructure.projection import (
    RecordHolderProjectionSource,
    RecordProjectionSource,
    SearchProjectionRepository,
    TagProjectionSource,
    build_record_projection,
    build_tag_projection,
)
from tests.support.catalogue import catalogue_name
from tests.support.database import TEST_WORKER
from tests.support.public_builds import NoPublicBuilds
from tests.support.record_categories import stored_category

GENERAL = 1
RESTRICTED = 2
_DOOR = CategoryIdentity(DoorShape("2x2", "Door"))


async def _builds(store: SearchProjectionRepository, *holders: RecordHolderProjectionSource) -> None:
    """Index the holders' builds, which record searches require to be approved."""
    for holder in holders:
        await store.replace(
            SearchProjection(
                "build",
                str(holder.build_id),
                holder.title,
                status="approved",
                values=(FieldValue("title", holder.title),),
            )
        )


async def test_record_heading_and_holder_matches(migrated_session_factory: async_sessionmaker[AsyncSession]) -> None:
    alice = RecordHolderProjectionSource(42, "Seamless 2x2 Door", {}, ("Alice",))
    bob = RecordHolderProjectionSource(57, "Flush Door", {}, ("Bob",))
    async with migrated_session_factory.begin() as session:
        source = RecordProjectionSource(
            record_id=GENERAL,
            criterion="fastest",
            build_kind="door",
            category_id=await stored_category(session, _DOOR),
            category=_DOOR,
            catalogue_name=catalogue_name("Fastest 2x2 Door", None),
        )
        store = SearchProjectionRepository(session)
        await _builds(store, alice, bob)
        await store.replace(
            build_record_projection(
                replace(
                    source,
                    record_id=RESTRICTED,
                    catalogue_name=CatalogueName(
                        FormalHeading("Fastest 2x2 Door", "Observerless"), "Fastest Observerless 2x2 Door"
                    ),
                ),
                (alice,),
            )
        )
        await store.replace(build_record_projection(source, (alice, bob)))

    service = SearchService(
        uow_factory=partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER),
        builds=NoPublicBuilds(),
    )
    for query, expected in (
        ("fastest 2x2 door", f"record:{GENERAL}"),
        ("fastest observerless 2x2 door", f"record:{RESTRICTED}"),
        ("fastest 2x2 Bob", f"record:{GENERAL}"),
        ("creator:Bob", f"record:{GENERAL}"),
    ):
        for scope in (SearchScope.ALL, SearchScope.RECORDS):
            result = await service.search(SearchRequest(query, scope=scope))
            assert result.hits[0].source_id == expected
    page = await service.search(SearchRequest("seamless Alice"))
    assert page.total == 2
    general = next(hit for hit in page.hits if hit.source_id == f"record:{GENERAL}")
    assert isinstance(general, RecordSearchHit)
    assert general.holder_build_ids == (42, 57)


async def test_record_measurements_match_one_known_holder(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    large = RecordHolderProjectionSource(42, "Large", {"volume": 120, "timing": [10, 8]})
    compact = RecordHolderProjectionSource(57, "Compact", {"volume": 80, "timing": [10, 15]})
    unknown = RecordHolderProjectionSource(60, "Unknown", {"volume": None, "timing": [10, 0]})
    async with migrated_session_factory.begin() as session:
        source = RecordProjectionSource(
            record_id=GENERAL,
            criterion="fastest",
            build_kind="door",
            category_id=await stored_category(session, _DOOR),
            category=_DOOR,
            catalogue_name=catalogue_name("Fastest", None),
        )
        store = SearchProjectionRepository(session)
        await _builds(store, large, compact, unknown)
        await store.replace(build_record_projection(source, (large, compact, unknown)))

    service = SearchService(
        uow_factory=partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER),
        builds=NoPublicBuilds(),
    )
    for scope in (SearchScope.RECORDS, SearchScope.ALL):
        query = "criterion:fastest volume<=100 opening_time<=0.5s"
        (hit,) = (await service.search(SearchRequest(query, scope=scope))).hits
        assert isinstance(hit, RecordSearchHit)
        assert hit.build_id == compact.build_id
        assert {name: metric.value for name, metric in hit.metrics.items()} == {
            "volume": 80,
            "opening_time": 10,
            "visible_opening_time": 15,
        }
        assert hit.matched_holder_id == compact.build_id
        assert hit.holder_build_ids == (42, 57, 60)

        (grouped,) = (await service.search(SearchRequest(query, scope=scope, group_by_build=True))).hits
        assert isinstance(grouped, BuildSearchHit)
        assert grouped.source_id == str(compact.build_id)
        assert grouped.records[0].matched
        assert grouped.records[0].metrics == hit.metrics

        for impossible in (
            "volume<=100 visible_opening_time<=10gt",
            "volume<=100 AND NOT visible_opening_time>=10gt",
            "volume IS NOT SET visible_opening_time>0",
        ):
            assert (await service.search(SearchRequest(impossible, scope=scope))).total == 0

    outside = await service.search(SearchRequest("NOT volume<=100", scope=SearchScope.RECORDS))
    assert {result.source_id for result in outside.hits} == {f"record:{GENERAL}"}
    only = await service.search(SearchRequest("NOT volume:[1 TO 200]", scope=SearchScope.RECORDS))
    assert only.total == 0

    for query, holder_id in (
        ("volume IS SET", large.build_id),
        ("volume IS NOT SET visible_opening_time:0", unknown.build_id),
        ("NOT (volume IS SET) visible_opening_time IS SET", unknown.build_id),
    ):
        (hit,) = (await service.search(SearchRequest(query, scope=SearchScope.RECORDS))).hits
        assert isinstance(hit, RecordSearchHit)
        assert hit.build_id == holder_id


async def test_build_presence_matches_indexed_values(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with migrated_session_factory.begin() as session:
        store = SearchProjectionRepository(session)
        await store.replace(
            SearchProjection(
                "build",
                "1",
                "Full",
                description="A description",
                status="approved",
                values=(
                    FieldValue("title", "Full"),
                    FieldValue("description", "A description"),
                    FieldValue("volume", Decimal(100)),
                    FieldValue("opening_time", Decimal(0)),
                ),
            )
        )
        await store.replace(
            SearchProjection("build", "2", "Partial", status="approved", values=(FieldValue("title", "Partial"),))
        )

    service = SearchService(
        uow_factory=partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER),
        builds=NoPublicBuilds(),
    )
    for query, expected in (
        ("volume IS SET opening_time IS SET", "1"),
        ("volume IS NOT SET description IS NOT SET", "2"),
        ("title IS SET description IS SET", "1"),
    ):
        (hit,) = (await service.search(SearchRequest(query, scope=SearchScope.BUILDS))).hits
        assert hit.source_id == expected


async def test_record_category_order_across_openings(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    holder = RecordHolderProjectionSource(42, "3x3 No Clocks Door", {})
    async with migrated_session_factory.begin() as session:
        store = SearchProjectionRepository(session)
        await _builds(store, holder)
        tag = build_tag_projection(
            TagProjectionSource(
                1, "no-clocks", "No Clocks", "restriction", "approved", "official", "none", None, ("Clockless",)
            )
        )
        assert tag is not None
        await store.replace(tag)
        for index, (size, extra) in enumerate((("10x10", False), ("3x3", True), ("3x4", False), ("3x3", False)), 1):
            title = f"Smallest {size} No Clocks{' Contained' if extra else ''} Door"
            category = CategoryIdentity(DoorShape(size, "Door"), (1, 2) if extra else (1,))
            category_id = await stored_category(session, category)
            record = TimelineTitle(
                build_kind="door", edition="Java", category_id=category_id, base_title="smallest", fingerprint=b""
            )
            record.id = index
            session.add(record)
            source = RecordProjectionSource(
                record_id=index,
                criterion="smallest",
                build_kind="door",
                category_id=category_id,
                category=category,
                catalogue_name=catalogue_name(title),
                category_values=(
                    FieldValue("category_tag_id", Decimal(1)),
                    FieldValue("restriction", "No Clocks"),
                    FieldValue("restriction", "Clockless"),
                ),
            )
            await store.replace(build_record_projection(source, (holder,)))

    service = SearchService(
        uow_factory=partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER), builds=NoPublicBuilds()
    )
    for query, expected in (
        ('restriction:"No Clocks"', [4, 3, 1, 2]),
        ("restriction:clockless", [4, 3, 1, 2]),
        ("No Clocks", [4, 3, 1, 2]),
        ("3x3 No Clocks", [4, 2, 3, 1]),
    ):
        result = await service.search(SearchRequest(query, scope=SearchScope.RECORDS))
        assert [hit.source_id for hit in result.hits] == [f"record:{n}" for n in expected]

    # The 3x3 record that allows more leads, unless the search asks for the other's restriction.
    for query, lead, other in (("3x3 No Clocks", 4, 2), ("3x3 No Clocks Contained", 2, 4)):
        request = SearchRequest(query, scope=SearchScope.RECORDS, collapse_variants=True, include_counts=True)
        page = await service.search(request)
        hits = {hit.source_id: hit for hit in page.hits if isinstance(hit, RecordSearchHit)}
        first = hits[f"record:{lead}"]
        assert page.hits[0] is first
        if query == "3x3 No Clocks":
            assert [variant.record_id for variant in first.variants] == [other]
            assert not first.more_variants
            assert page.total == 3
            assert page.counts is not None
            assert page.counts[SearchScope.RECORDS] == 3
    page = await service.search(
        SearchRequest("No Clocks", scope=SearchScope.RECORDS, variants_of=RecordReference("record", 2))
    )
    assert {hit.source_id for hit in page.hits} == {"record:2", "record:4"}
