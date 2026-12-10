"""Published records serialize through Litestar without an intermediate API model."""

from dataclasses import asdict, replace
from datetime import UTC, datetime
from decimal import Decimal
from unittest.mock import create_autospec

import httpx
import pytest
from litestar import Litestar, get, post
from litestar.di import Provide

from squid.api.errors import exception_handlers
from squid.api.security import ANONYMOUS
from squid.api.v1.records import (
    get_door_ranges,
    get_record,
    get_record_choices,
    list_door_ranges,
    list_holder_changes,
    list_record_categories,
    list_records,
    lookup_record,
    record_category_filters,
    record_filters,
)
from squid.api.v1.schemas.builds import door_opening_filter
from squid.core.builds.application import PublicBuildDimensions, PublicBuildPreview, PublicBuildSummary, PublicBuildTag
from squid.core.builds.application.queries import PublicBuildCreator, PublicBuildStatus
from squid.core.builds.domain import BuildCategory, DoorOpeningFilter
from squid.core.door_ranges.application.analysis import (
    DoorRangeQuery,
    DoorRangeResult,
    RangeLabels,
    RangeTag,
    analyze_door_widths,
)
from squid.core.door_ranges.application.ports import RangeListFilters
from squid.core.door_ranges.application.publication import RangePublicationService
from squid.core.door_ranges.application.snapshots import RangeAttempt, RangePublication, RangeRegistration
from squid.core.filters import SetMatchMode
from squid.core.pagination import Page, PageAnchor, PageCursor, PageSelector
from squid.core.records.application import PublicRecordQueryService
from squid.core.records.application.metrics import MetricUnit, RecordMetric
from squid.core.records.application.read_models import (
    GroupedStanding,
    PublicRecordDetail,
    PublicRecordSummary,
    RecordCategoryChoices,
    RecordCategorySort,
    RecordCategorySummary,
    RecordFilterOption,
    RecordHolderChange,
    RecordListFilters,
    RecordListSort,
)
from squid.core.records.application.standings import RecordStatus, StandingHolder, StandingOutcome, TitleStanding
from squid.core.records.domain import (
    BuildKind,
    CandidateGap,
    RecordCriterion,
    RecordFact,
    RecordVersionShortcut,
)
from squid.core.records.domain.categories import CategoryIdentity, DoorShape
from squid.core.records.domain.regions.widths import RegionAnalysisStatus, SmallestRegionAnalysis
from tests.support.catalogue import catalogue_name
from tests.unit.api.fakes import build_application

_DEPENDENCIES = {
    "caller": Provide(lambda: ANONYMOUS, sync_to_thread=False),
    "category_filters": Provide(record_category_filters, sync_to_thread=False),
    "filters": Provide(record_filters, sync_to_thread=False),
    "door_opening": Provide(door_opening_filter, sync_to_thread=False),
}

_STANDING = TitleStanding(
    2222,
    None,
    1,
    CategoryIdentity(DoorShape("2x3", "Door")),
    RecordCriterion.FASTEST,
    StandingOutcome((StandingHolder(42, {}),)),
    catalogue_name=catalogue_name("Fastest 2x3 door", "All versions"),
)


async def test_record_categories_serialize_names_and_records() -> None:
    name = catalogue_name("2x3 door")
    category = RecordCategorySummary.of((GroupedStanding(_STANDING, name, name, search_match=True),), {})
    records = create_autospec(PublicRecordQueryService, instance=True)
    records.list_categories.return_value = (
        Page(items=(category,), total=3, next=PageAnchor(offset=1), prev=None),
        (RecordCriterion.SMALLEST, RecordCriterion.FASTEST),
    )
    handler = get("/categories", dependencies={"records": Provide(lambda: records, sync_to_thread=False)})(
        list_record_categories.fn
    )
    app = Litestar([handler], dependencies=_DEPENDENCIES, exception_handlers=exception_handlers())

    # Litestar annotates ASGI scopes more narrowly than httpx's mutable dictionaries.
    transport = httpx.ASGITransport(app=app)  # type: ignore[bad-argument-type]
    async with httpx.AsyncClient(transport=transport, base_url="https://test") as client:
        response = await client.get(
            "/categories", params={"sort": "recently_changed", "offset": 1, "q": "slime criterion:fastest"}
        )
        rejected = await client.get("/categories", params={"opening": "3x3x3x3"})

    assert response.status_code == 200
    body = response.json()
    (item,) = body["items"]
    assert item["catalogue_name"]["formal"]["first_line"] == "2x3 door"
    assert [record["record_id"] for record in item["records"]] == [2222]
    assert item["records"][0]["search_match"] is True
    assert body["next"] == {"offset": 1, "cursor": None}
    assert body["criteria"] == ["smallest", "fastest"]
    kwargs = records.list_categories.call_args.kwargs
    assert kwargs["filters"].query == "slime criterion:fastest"
    assert kwargs["sort"] is RecordCategorySort.RECENTLY_CHANGED
    assert kwargs["selector"] == PageSelector(offset=1)
    assert rejected.status_code == 400


@pytest.mark.asyncio
async def test_record_choices_serialize_options_and_pass_filters() -> None:
    choices = RecordCategoryChoices(
        criteria=(RecordCriterion.FASTEST,),
        openings=("2x3",),
        door_orientations=("Door",),
        extender_directions=("Upward",),
        patterns=(RecordFilterOption("full", "Full", available=False),),
        restrictions=(RecordFilterOption("glass", "Glass", "component"),),
        tags=(),
        creators=(RecordFilterOption("7", "Alice"),),
    )
    records = create_autospec(PublicRecordQueryService, instance=True)
    records.choices.return_value = choices
    handler = get("/choices", dependencies={"records": Provide(lambda: records, sync_to_thread=False)})(
        get_record_choices.fn
    )
    app = Litestar([handler], dependencies=_DEPENDENCIES, exception_handlers=exception_handlers())

    # Litestar annotates ASGI scopes more narrowly than httpx's mutable dictionaries.
    transport = httpx.ASGITransport(app=app)  # type: ignore[bad-argument-type]
    async with httpx.AsyncClient(transport=transport, base_url="https://test") as client:
        response = await client.get(
            "/choices",
            params={
                "opening": "2+x1-3, tall",
                "pattern_slug": ["full", "funnel"],
                "restriction_match": "exact",
                "creator_name_id": [7, 8],
                "creator_match": "all",
            },
        )

    assert response.status_code == 200
    assert response.json() == {
        "criteria": ["fastest"],
        "openings": ["2x3"],
        "door_orientations": ["Door"],
        "extender_directions": ["Upward"],
        "patterns": [{"value": "full", "name": "Full", "restriction_type": None, "available": False}],
        "restrictions": [{"value": "glass", "name": "Glass", "restriction_type": "component", "available": True}],
        "tags": [],
        "creators": [{"value": "7", "name": "Alice", "restriction_type": None, "available": True}],
    }
    kwargs = records.choices.call_args.kwargs
    assert kwargs["filters"] == RecordListFilters(
        door_opening=DoorOpeningFilter.parse("2+x1-3, tall"),
        pattern_slugs=("full", "funnel"),
        restriction_match=SetMatchMode.EXACT,
        creator_name_ids=(7, 8),
        creator_match=SetMatchMode.ALL,
    )


async def test_holder_changes_serialize_both_sides_and_pass_filters() -> None:
    change = RecordHolderChange(
        record_id=2222,
        catalogue_name=catalogue_name("Fastest 2x3 door"),
        criterion=RecordCriterion.FASTEST,
        build_kind=BuildKind.DOOR,
        edition="Java",
        published_at=datetime(2026, 9, 1, tzinfo=UTC),
        holder_build_ids=(42,),
        previous_holder_build_ids=(41,),
        metrics={"opening_time": RecordMetric.render(8, MetricUnit.GAME_TICKS)},
        previous_metrics={"opening_time": RecordMetric.render(10, MetricUnit.GAME_TICKS)},
    ).with_builds({42: _holder()})
    records = create_autospec(PublicRecordQueryService, instance=True)
    records.holder_changes.return_value = (change,)
    handler = get("/changes", dependencies={"records": Provide(lambda: records, sync_to_thread=False)})(
        list_holder_changes.fn
    )
    app = Litestar([handler], dependencies=_DEPENDENCIES)

    # Litestar annotates ASGI scopes more narrowly than httpx's mutable dictionaries.
    transport = httpx.ASGITransport(app=app)  # type: ignore[bad-argument-type]
    async with httpx.AsyncClient(transport=transport, base_url="https://test") as client:
        response = await client.get("/changes", params={"version_scope": "up_to_date", "build_kind": "door"})
        too_many = await client.get("/changes", params={"limit": 21})

    assert response.status_code == 200
    (item,) = response.json()
    assert item["kind"] == "broken"
    assert (item["holder_build_ids"], item["previous_holder_build_ids"]) == ([42], [41])
    assert [holder["build_id"] for holder in item["holders"]] == [42]
    assert item["previous_holders"] == []
    assert item["previous_metrics"]["opening_time"]["display"] == "10 gt"
    kwargs = records.holder_changes.call_args.kwargs
    assert kwargs["filters"] == RecordListFilters(
        build_kinds=(BuildKind.DOOR,), version_scope=RecordVersionShortcut.UP_TO_DATE
    )
    assert too_many.status_code == 400


async def test_record_listing_serializes_holders_and_metrics_and_passes_filters() -> None:
    record = PublicRecordSummary.from_standing(
        replace(
            _STANDING,
            metrics={"opening_time": RecordMetric.render(8, MetricUnit.GAME_TICKS)},
            holder_since=datetime(2026, 8, 1, tzinfo=UTC),
        ),
        {42: _holder()},
    )
    records = create_autospec(PublicRecordQueryService, instance=True)
    records.list_page.return_value = Page(
        items=(record,), total=2, next=PageAnchor(cursor=PageCursor("title", "x", 7)), prev=None
    )
    handler = get("/records", dependencies={"records": Provide(lambda: records, sync_to_thread=False)})(list_records.fn)
    app = Litestar([handler], dependencies=_DEPENDENCIES)

    # Litestar annotates ASGI scopes more narrowly than httpx's mutable dictionaries.
    transport = httpx.ASGITransport(app=app)  # type: ignore[bad-argument-type]
    async with httpx.AsyncClient(transport=transport, base_url="https://test") as client:
        response = await client.get(
            "/records",
            params={"build_kind": "door", "status": "unresolved", "tag_slug": ["flush", "flush"], "sort": "title"},
        )

    assert response.status_code == 200
    (item,) = response.json()["items"]
    assert item["holders"] == [
        {
            "build_id": 42,
            "catalogue_name": asdict(catalogue_name("Fastest 2x3 door")),
            "given_name": None,
            "creators": [{"name": "Alice", "account_id": None}],
            "preview": {
                "kind": "render",
                "url": "https://media.example/render.png",
                "width": None,
                "height": None,
                "thumbnail_url": None,
                "medium_url": None,
            },
            "status": "approved",
            "details_need_verification": True,
        }
    ]
    assert item["metrics"] == {"opening_time": {"value": 8, "unit": "game_ticks", "display": "8 gt"}}
    assert item["holder_since"] == "2026-08-01T00:00:00Z"
    assert item["category_id"] == 1
    assert item["status"] == "resolved"
    kwargs = records.list_page.call_args.kwargs
    assert kwargs["sort"] is RecordListSort.TITLE
    assert kwargs["filters"] == RecordListFilters(
        build_kinds=(BuildKind.DOOR,), statuses=(RecordStatus.UNRESOLVED,), tag_slugs=("flush",)
    )


@pytest.mark.parametrize(
    ("criterion", "volume_first"),
    [(RecordCriterion.FASTEST_SMALLEST, True), (RecordCriterion.SMALLEST_FASTEST, False)],
)
def test_record_detail_orders_stored_gaps_by_comparison_priority(
    criterion: RecordCriterion, volume_first: bool
) -> None:
    volume, timing, date = RecordFact.FIXED_VOLUME, RecordFact.OPENING_VISIBLE, RecordFact.COMPLETION_AT
    outcome = replace(_STANDING.outcome, gaps=tuple(CandidateGap(42, fact) for fact in (date, volume, timing)))
    standing = replace(_STANDING, criterion=criterion, outcome=outcome)
    detail = PublicRecordDetail.from_standing(standing, {42: _holder()})
    assert [gap.field for gap in detail.gaps] == ([volume, timing, date] if volume_first else [timing, volume, date])


def _holder() -> PublicBuildSummary:
    return PublicBuildSummary(
        id=42,
        revision=3,
        catalogue_name=catalogue_name("Fastest 2x3 door"),
        given_name=None,
        status=PublicBuildStatus.APPROVED,
        category=BuildCategory.DOOR,
        dimensions=PublicBuildDimensions(width=5, height=6, depth=None),
        creators=(PublicBuildCreator("Alice", None),),
        tags=(PublicBuildTag(key="official_delay", name="Delay", value=Decimal("1.5"), unit="second"),),
        preview=PublicBuildPreview(kind="render", url="https://media.example/render.png"),
        version_spec=">=1.21",
        versions=("Java 1.21.5",),
        version_ranges=(),
        opening_time=8,
        closing_time=None,
        created_at=datetime(2026, 8, 1, 9, 30, tzinfo=UTC),
        updated_at=None,
        details_need_verification=True,
    )


async def test_record_detail_serializes_the_application_read_model() -> None:
    records = create_autospec(PublicRecordQueryService, instance=True)
    records.get.return_value = replace(
        PublicRecordDetail.from_standing(_STANDING, {42: _holder()}), refresh_pending=True
    )
    handler = get(
        "/records/{record_id:int}",
        dependencies={
            "records": Provide(lambda: records, sync_to_thread=False),
            "application": Provide(build_application, sync_to_thread=False),
        },
    )(get_record.fn)
    app = Litestar([handler], dependencies=_DEPENDENCIES)

    transport = httpx.ASGITransport(app=app)  # type: ignore[bad-argument-type]
    async with httpx.AsyncClient(transport=transport, base_url="https://test") as client:
        response = await client.get("/records/2222?version=up_to_date")

    assert response.status_code == 200
    assert records.get.call_args.kwargs["version"] == "up_to_date"
    assert response.json() == {
        "record_id": 2222,
        "catalogue_name": asdict(catalogue_name("Fastest 2x3 door", "All versions")),
        "build_kind": "door",
        "criterion": "fastest",
        "category_id": 1,
        "edition": "Java",
        "release": None,
        "tied_builds": [],
        "contender_builds": [],
        "gaps": [],
        "metrics": {},
        "frontier": None,
        "holder_since": None,
        "history": [],
        "releases": [],
        "criteria": [],
        "changed_at": None,
        "refresh_pending": True,
        "retired_at": None,
        "published_at": None,
        "previous_publication_at": None,
        "viewer": None,
        "range_query_id": None,
        "opening_regions": None,
        "contenders": None,
        "holder_media": [],
        "holder_builds": [
            {
                "id": 42,
                "revision": 3,
                "catalogue_name": asdict(catalogue_name("Fastest 2x3 door")),
                "given_name": None,
                "status": "approved",
                "category": "Door",
                "dimensions": {"width": 5, "height": 6, "depth": None},
                "creators": [{"name": "Alice", "account_id": None}],
                "record_summary": {"held_count": 0, "former_count": 0},
                "credits": [],
                # Decimal tag values travel as strings so clients keep their exact precision.
                "tags": [{"key": "official_delay", "name": "Delay", "value": "1.5", "unit": "second", "edition": None}],
                "preview": {
                    "kind": "render",
                    "url": "https://media.example/render.png",
                    "width": None,
                    "height": None,
                    "thumbnail_url": None,
                    "medium_url": None,
                },
                "version_spec": ">=1.21",
                "compatibility": None,
                "versions": ["Java 1.21.5"],
                "version_ranges": [],
                "opening_time": 8,
                "closing_time": None,
                "created_at": "2026-08-01T09:30:00Z",
                "updated_at": None,
                "dimensions_approximate": False,
                "reported_volume": None,
                "reported_volume_approximate": False,
                "volume": None,
                "volume_approximate": False,
                "volume_conflict": False,
                "opening_time_approximate": False,
                "closing_time_approximate": False,
                "timing_convention": None,
                "details_need_verification": True,
            }
        ],
    }
    schemas = app.openapi_schema.to_schema()["components"]["schemas"]
    assert schemas["RecordView"]["properties"]["holder_builds"]["items"] == {
        "$ref": "#/components/schemas/PublicBuildSummary"
    }


@pytest.mark.parametrize("status", [RegionAnalysisStatus.EXACT, RegionAnalysisStatus.TIMED_OUT])
async def test_range_lookup_serializes_live_analysis_and_validates_dimensions(status: RegionAnalysisStatus) -> None:
    publications = create_autospec(RangePublicationService, instance=True)
    analysis = analyze_door_widths((), height=3).analysis
    if status is RegionAnalysisStatus.TIMED_OUT:
        analysis = SmallestRegionAnalysis(status, diagnostic="Elapsed-time limit exceeded.")
    query = DoorRangeQuery(height=3)
    publications.lookup.return_value = DoorRangeResult(
        query,
        datetime(2026, 8, 10, 12, tzinfo=UTC),
        analysis,
        (),
        labels=RangeLabels(restrictions=(RangeTag(7, "Width", "width", "at_most", "4"),), version="Java 1.21.5"),
    )
    application = build_application(range_publication=publications)
    handler = post(
        "/records/lookup",
        status_code=200,
        dependencies={"application": Provide(lambda: application, sync_to_thread=False)},
    )(lookup_record.fn)
    app = Litestar([handler], dependencies=_DEPENDENCIES)
    transport = httpx.ASGITransport(app=app)  # type: ignore[bad-argument-type]
    async with httpx.AsyncClient(transport=transport, base_url="https://test") as client:
        response = await client.post("/records/lookup", json={"height": 3})
        assert response.status_code == 200
        body = response.json()
        assert body["query"]["axis"] == "width"
        assert body["query"]["maximum"] is None
        assert body["analysis"]["status"] == status.value
        if status is RegionAnalysisStatus.TIMED_OUT:
            assert body["analysis"]["regions"] == []
        else:
            assert body["analysis"]["regions"][0]["domain"]["maximum"] is None
        assert body["labels"] == {
            "types": [],
            "restrictions": [{"id": 7, "name": "Width", "slug": "width", "operator": "at_most", "value": "4"}],
            "version": "Java 1.21.5",
        }
        assert body["holders"] == []
        publications.lookup.assert_awaited_once_with(query)
        publications.lookup.reset_mock()
        for invalid in (
            {"height": 3, "opening": [1, 3, 1]},
            {"height": 0},
            {"height": True},
            {"height": 1.5},
            {"height": 3, "depth": False},
            {"height": 3, "minimum": "1"},
            {"height": 3, "maximum": 1.5},
            {"height": 3, "minimum": 5, "maximum": 4},
            {"height": 3, "axis": "height"},
            {"height": 3, "criterion": "fastest"},
            {"height": 3, "unexpected": True},
        ):
            response = await client.post("/records/lookup", json=invalid)
            assert response.status_code == 400, invalid
        publications.lookup.assert_not_called()
    schemas = app.openapi_schema.to_schema()["components"]["schemas"]
    assert "DoorRangeQuery" in schemas
    assert "DoorRangeResult" in schemas


async def test_registered_ranges_list_filters_and_names_their_tags() -> None:
    publications = create_autospec(RangePublicationService, instance=True)
    registration = RangeRegistration(
        7,
        DoorRangeQuery(height=3, type_ids=frozenset({20})),
        published_at=datetime(2026, 11, 14, tzinfo=UTC),
        last_checked_at=None,
        refresh_pending=False,
        labels=RangeLabels(types=(RangeTag(20, "Flush", "flush"),)),
    )
    publications.list_page.return_value = Page(items=(registration,), total=1, next=None, prev=None)
    handler = get(
        "/records/ranges/door",
        dependencies={"publications": Provide(lambda: publications, sync_to_thread=False)},
    )(list_door_ranges.fn)
    app = Litestar([handler], dependencies=_DEPENDENCIES)
    transport = httpx.ASGITransport(app=app)  # type: ignore[bad-argument-type]
    async with httpx.AsyncClient(transport=transport, base_url="https://test") as client:
        response = await client.get("/records/ranges/door", params={"orientation": "Door", "height": 3})
        assert response.status_code == 200
        (item,) = response.json()["items"]
        assert item["query_id"] == 7
        assert item["labels"]["types"] == [
            {"id": 20, "name": "Flush", "slug": "flush", "operator": None, "value": None}
        ]
        assert item["published_at"] == "2026-11-14T00:00:00Z"
        assert publications.list_page.call_args.args == (RangeListFilters(("Door",), (3,), ()),)
        assert (await client.get("/records/ranges/door", params={"height": 0})).status_code == 400


async def test_published_ranges_show_active_and_failed_latest_attempts() -> None:
    publications = create_autospec(RangePublicationService, instance=True)
    moment = datetime(2026, 11, 14, tzinfo=UTC)
    active = RangeAttempt(
        1,
        7,
        1,
        3,
        moment,
        moment,
        is_active=True,
        result=analyze_door_widths((), height=3),
        error=None,
        snapshot_hash="abc",
        captured_at=moment,
    )
    latest = RangeAttempt(
        2,
        7,
        2,
        3,
        moment,
        moment,
        is_active=False,
        result=None,
        error="cancelled",
        snapshot_hash="def",
        captured_at=moment,
    )
    publications.get.return_value = RangePublication(7, DoorRangeQuery(height=3), active, latest)
    handler = get(
        "/records/ranges/door/{query_id:int}",
        dependencies={"publications": Provide(lambda: publications, sync_to_thread=False)},
    )(get_door_ranges.fn)
    app = Litestar([handler], dependencies=_DEPENDENCIES)
    transport = httpx.ASGITransport(app=app)  # type: ignore[bad-argument-type]
    async with httpx.AsyncClient(transport=transport, base_url="https://test") as client:
        response = await client.get("/records/ranges/door/7")
        assert response.status_code == 200
        body = response.json()
        assert body["query_id"] == 7
        assert body["active"]["id"] == 1
        assert body["active"]["result"]["analysis"]["status"] == "exact"
        assert body["latest"]["error"] == "cancelled"
        assert body["latest"]["snapshot_hash"] == "def"
        assert body["latest"]["result"] is None
        publications.get.assert_awaited_once_with(7)
        publications.publish.assert_not_called()
        publications.register.assert_not_called()
