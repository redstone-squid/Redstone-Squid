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
    list_door_ranges,
    list_holder_changes,
    list_record_categories,
    list_records,
    lookup_record,
)
from squid.api.v1.schemas.builds import door_opening_filter
from squid.core.builds.application import PublicBuildDimensions, PublicBuildPreview, PublicBuildSummary, PublicBuildTag
from squid.core.builds.application.queries import PublicBuildCreator, PublicBuildStatus
from squid.core.builds.domain import BuildCategory, DoorOpeningFilter, OpeningChoice
from squid.core.builds.domain.expansion import DoorParameterization, ExpansionBranch
from squid.core.builds.domain.expansion_evaluation import PointStatus
from squid.core.pagination import Page, PageAnchor, PageCursor, PageSelector
from squid.core.records.application import PublicRecordQueryService
from squid.core.records.application.doors.live import LiveDoorConfiguration, LiveDoorRecord
from squid.core.records.application.doors.range_analysis import (
    DoorRangeQuery,
    DoorRangeResult,
    RangeLabels,
    RangeTag,
    analyze_door_widths,
)
from squid.core.records.application.doors.range_ports import RangeListFilters
from squid.core.records.application.doors.range_publication import RangePublicationService
from squid.core.records.application.doors.range_snapshots import RangeAttempt, RangePublication, RangeRegistration
from squid.core.records.application.metrics import MetricUnit, RecordMetric
from squid.core.records.application.models import (
    ChoiceCount,
    CreatorCount,
    PublicRecordDetail,
    PublicRecordSummary,
    PublishedRecordResult,
    RecordCategoryChoices,
    RecordCategorySort,
    RecordCategorySummary,
    RecordHolderChange,
    RecordListFilters,
    RecordListSort,
    RecordStatus,
    TagCount,
)
from squid.core.records.domain import (
    BuildKind,
    CandidateGap,
    RecordCriterion,
    RecordFact,
    RecordResolution,
    RecordVersionShortcut,
)
from squid.core.records.domain.door_evidence import DoorParameterizationSource, DoorRecordEvidence
from squid.core.records.domain.regions.widths import RegionAnalysisStatus, SmallestRegionAnalysis
from squid.core.tags.domain import TagSemanticKind
from tests.support.catalogue import catalogue_name
from tests.unit.api.fakes import build_services

_DEPENDENCIES = {
    "caller": Provide(lambda: ANONYMOUS, sync_to_thread=False),
    "door_opening": Provide(door_opening_filter, sync_to_thread=False),
}

_RECORD = PublishedRecordResult(
    result_id=7,
    definition_id=3,
    record_id=2222,
    catalogue_name=catalogue_name("Fastest 2x3 door", "All versions"),
    criterion=RecordCriterion.FASTEST,
    build_kind=BuildKind.DOOR,
    category_key="door:door|2x3|t[]|Door:r[]:p[]",
    holder_build_ids=(42,),
    computed_at=datetime(2026, 8, 10, 12, tzinfo=UTC),
    last_checked_at=datetime(2026, 8, 11, 12, tzinfo=UTC),
    refresh_pending=True,
)
_RECORD_JSON = {
    "result_id": 7,
    "definition_id": 3,
    "record_id": 2222,
    "catalogue_name": asdict(catalogue_name("Fastest 2x3 door", "All versions")),
    "criterion": RecordCriterion.FASTEST.value,
    "build_kind": BuildKind.DOOR.value,
    "category_key": "door:door|2x3|t[]|Door:r[]:p[]",
    "holder_build_ids": [42],
    "tied_build_ids": [],
    "computed_at": "2026-08-10T12:00:00Z",
    "last_checked_at": "2026-08-11T12:00:00Z",
    "refresh_pending": True,
    "version_id": None,
    "release": None,
    "metrics": {},
    "holder_since": None,
    "status": "resolved",
    "edition": "Java",
}


async def test_record_categories_serialize_names_records_and_choices() -> None:
    category = RecordCategorySummary.of((_RECORD,), {})
    choices = RecordCategoryChoices(
        matching=ChoiceCount(3, 2),
        kinds={BuildKind.DOOR: ChoiceCount(3, 2)},
        criteria={RecordCriterion.FASTEST: ChoiceCount(3, 2)},
        openings=(OpeningChoice("2x3", 2),),
        door_orientations={"Door": ChoiceCount(3, 2)},
        tags=(TagCount("glass", "Glass", 2, 1, TagSemanticKind.RESTRICTION, "component"),),
        creators=(CreatorCount(7, "Alice", 3, 2),),
    )
    records = create_autospec(PublicRecordQueryService, instance=True)
    records.list_categories.return_value = (
        Page(items=(category,), total=3, next=PageAnchor(offset=1), prev=None),
        choices,
    )
    handler = get("/categories", dependencies={"records": Provide(lambda: records, sync_to_thread=False)})(
        list_record_categories.fn
    )
    app = Litestar([handler], dependencies=_DEPENDENCIES, exception_handlers=exception_handlers())

    # Litestar annotates ASGI scopes more narrowly than httpx's mutable dictionaries.
    transport = httpx.ASGITransport(app=app)  # type: ignore[bad-argument-type]
    async with httpx.AsyncClient(transport=transport, base_url="https://test") as client:
        response = await client.get(
            "/categories",
            params={
                "opening": "2+x1-3, tall",
                "any_pattern_slug": ["full", "funnel"],
                "unrestricted": "true",
                "creator_name_id": 7,
                "sort": "recently_changed",
                "offset": 1,
            },
        )
        rejected = await client.get("/categories", params={"opening": "3x3x3x3"})

    assert response.status_code == 200
    body = response.json()
    (item,) = body["items"]
    assert item["catalogue_name"]["formal"]["first_line"] == "2x3 door"
    assert [record["record_id"] for record in item["records"]] == [2222]
    assert body["next"] == {"offset": 1, "cursor": None}
    assert body["choices"] == {
        "matching": {"records": 3, "builds": 2},
        "kinds": {"door": {"records": 3, "builds": 2}},
        "criteria": {"fastest": {"records": 3, "builds": 2}},
        "openings": [{"expression": "2x3", "builds": 2}],
        "door_orientations": {"Door": {"records": 3, "builds": 2}},
        "tags": [
            {
                "slug": "glass",
                "name": "Glass",
                "records": 2,
                "builds": 1,
                "role": "restriction",
                "restriction_type": "component",
            }
        ],
        "creators": [{"id": 7, "name": "Alice", "records": 3, "builds": 2}],
    }
    kwargs = records.list_categories.call_args.kwargs
    assert kwargs["version_scope"] is RecordVersionShortcut.ALL_TIME
    assert kwargs["sort"] is RecordCategorySort.RECENTLY_CHANGED
    assert kwargs["selector"] == PageSelector(offset=1)
    assert kwargs["filters"] == RecordListFilters(
        door_opening=DoorOpeningFilter.parse("2+x1-3, tall"),
        any_pattern_slugs=("full", "funnel"),
        unrestricted=True,
        creator_name_ids=(7,),
    )
    assert rejected.status_code == 400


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
    assert kwargs["version_scope"] is RecordVersionShortcut.UP_TO_DATE
    assert kwargs["filters"] == RecordListFilters(build_kinds=(BuildKind.DOOR,))
    assert too_many.status_code == 400


async def test_record_listing_serializes_holders_and_metrics_and_passes_filters() -> None:
    record = PublicRecordSummary.with_builds(
        replace(
            _RECORD,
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
            "author_name": None,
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
            "ai_generated": True,
        }
    ]
    assert item["metrics"] == {"opening_time": {"value": 8, "unit": "game_ticks", "display": "8 gt"}}
    assert item["holder_since"] == "2026-08-01T00:00:00Z"
    assert item["category_key"] == "door:door|2x3|t[]|Door:r[]:p[]"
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
    result = replace(
        _RECORD, criterion=criterion, gaps=tuple(CandidateGap(42, fact) for fact in (date, volume, timing))
    )
    detail = PublicRecordDetail.with_builds(result, {42: _holder()})
    assert [gap.field for gap in detail.gaps] == ([volume, timing, date] if volume_first else [timing, volume, date])


def _holder() -> PublicBuildSummary:
    return PublicBuildSummary(
        id=42,
        revision=3,
        catalogue_name=catalogue_name("Fastest 2x3 door"),
        author_name=None,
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
        ai_generated=True,
    )


@pytest.mark.parametrize("expanded", [False, True])
async def test_record_detail_serializes_the_application_read_model(expanded: bool) -> None:
    holder = PublicBuildSummary(
        id=42,
        revision=3,
        catalogue_name=catalogue_name("Fastest 2x3 door"),
        author_name=None,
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
        ai_generated=True,
    )
    records = create_autospec(PublicRecordQueryService, instance=True)
    evidence = (
        DoorRecordEvidence(
            evaluation=LiveDoorRecord(
                opening=(2, 3, 1),
                criterion=RecordCriterion.FASTEST,
                version_id=None,
                evaluated_at=_RECORD.computed_at,
                resolution=RecordResolution(holder_ids=(42,)),
                holder_configuration_ids=(0,),
                configurations=(
                    LiveDoorConfiguration(
                        id=0,
                        build_id=42,
                        branch_index=0,
                        membership=PointStatus.SUPPORTED,
                        parameters=(("n", 2),),
                        volume=10,
                    ),
                ),
            ),
            sources=(
                DoorParameterizationSource(
                    build_id=42,
                    parameterization=DoorParameterization(
                        branches=(ExpansionBranch(volume="5n"),),
                    ),
                ),
            ),
        )
        if expanded
        else None
    )
    records.get.return_value = PublicRecordDetail.with_builds(
        replace(_RECORD, door_evidence=evidence), {holder.id: holder}
    )
    handler = get(
        "/records/{record_id:int}",
        dependencies={
            "records": Provide(lambda: records, sync_to_thread=False),
            "services": Provide(build_services, sync_to_thread=False),
        },
    )(get_record.fn)
    app = Litestar([handler], dependencies=_DEPENDENCIES)

    transport = httpx.ASGITransport(app=app)  # type: ignore[bad-argument-type]
    async with httpx.AsyncClient(transport=transport, base_url="https://test") as client:
        response = await client.get(f"/records/{_RECORD.record_id}")

    assert response.status_code == 200
    assert response.json() == {
        **_RECORD_JSON,
        "frontier": None,
        "frontier_configurations": None,
        "frontier_history": [],
        "door_evidence": evidence.model_dump(mode="json") if evidence is not None else None,
        "viewer": None,
        "gaps": [],
        "tied_builds": [],
        "contender_builds": [],
        "history": [],
        "siblings": [],
        "release_coverage": None,
        "retired_at": None,
        "range_query_id": None,
        "opening_regions": None,
        "holder_media": [],
        "holder_builds": [
            {
                "id": 42,
                "revision": 3,
                "catalogue_name": asdict(catalogue_name("Fastest 2x3 door")),
                "author_name": None,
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
                "versions": ["Java 1.21.5"],
                "version_ranges": [],
                "opening_time": 8,
                "closing_time": None,
                "created_at": "2026-08-01T09:30:00Z",
                "updated_at": None,
                "ai_generated": True,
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
    services = build_services(range_publication=publications)
    handler = post(
        "/records/lookup",
        status_code=200,
        dependencies={"services": Provide(lambda: services, sync_to_thread=False)},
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
        publications.lookup.assert_awaited_once_with(query, context=ANONYMOUS.context())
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
        publications.get.assert_awaited_once_with(7, context=ANONYMOUS.context())
        publications.publish.assert_not_called()
        publications.register.assert_not_called()
