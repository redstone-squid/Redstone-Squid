"""Computed record read routes."""

from dataclasses import dataclass
from typing import Annotated

from litestar import Response, Router, get, post
from litestar.di import Provide
from litestar.params import FromPath, FromQuery, JSONBody, PathParameter, QueryParameter
from msgspec import Meta

from squid.api.contract import ANONYMOUS, DEVICE, SERVICE, WEB, WEB_WRITE, contract, transport_only
from squid.api.dependencies import (
    CurrentCaller,
    PublicRecords,
    RangePublications,
    RecordAdministration,
    Records,
    Services,
    get_public_records,
    get_range_publication,
    get_record_administration,
    get_records,
)
from squid.api.errors import responses
from squid.api.exports import FormatParam, export_contract, export_response
from squid.api.idempotency import reserve_idempotent_before_request
from squid.api.pagination import (
    CursorParam,
    ListResponse,
    OffsetParam,
    Page,
    PageAnchor,
    PageSizeParam,
    resolve_selector,
)
from squid.api.security import requires
from squid.api.v1.browser_views import BrowserViews, RecordView
from squid.api.v1.schemas.builds import DoorOpening, door_opening_filter
from squid.core.builds.domain import DoorOpeningFilter, DoorOrientationLiteral
from squid.core.exports import ExportFormat
from squid.core.pagination import ChronologicalSort, PageSelector
from squid.core.permissions.domain.catalogue import RECORD_ENTRY_INSPECT, RECORD_ENTRY_REBUILD
from squid.core.records.application.door_queries import DoorPointQuery, DoorPointResult
from squid.core.records.application.expansion_regions import DoorRangeQuery, DoorRangeResult
from squid.core.records.application.live import DoorRecordQuery
from squid.core.records.application.models import (
    PublicRecordSummary,
    RecomputeItem,
    RecordCategoryChoices,
    RecordCategorySort,
    RecordCategorySummary,
    RecordDrift,
    RecordHolderChange,
    RecordInspection,
    RecordListFilters,
    RecordListSort,
    RecordStatus,
)
from squid.core.records.application.published_points import PublishedDoorPoint
from squid.core.records.application.range_ports import RangeListFilters
from squid.core.records.application.range_snapshots import RangePublication, RangeRegistration
from squid.core.records.application.region_publications import (
    DoorRegionPublication,
    PointPublication,
)
from squid.core.records.domain import BuildKind, RecordCriterion, VersionScope
from squid.core.records.errors import RecordNotFoundError
from squid.core.versions.domain import Edition


@dataclass
class RecordCategoryPage:
    """One page of record categories, with what the listing could be narrowed to."""

    items: list[RecordCategorySummary]
    total: int
    next: PageAnchor | None
    prev: PageAnchor | None
    choices: RecordCategoryChoices


def record_filters(
    door_opening: DoorOpeningFilter,
    build_kind: FromQuery[list[BuildKind] | None] = None,
    criterion: FromQuery[list[RecordCriterion] | None] = None,
    edition: FromQuery[Edition | None] = None,
    version_scope: FromQuery[list[VersionScope] | None] = None,
    status: FromQuery[list[RecordStatus] | None] = None,
    tag_id: FromQuery[list[int] | None] = None,
    tag_slug: FromQuery[list[str] | None] = None,
    door_orientation: FromQuery[list[DoorOrientationLiteral] | None] = None,
    exact_tags: FromQuery[bool] = False,
) -> RecordListFilters:
    return RecordListFilters(
        tuple(dict.fromkeys(build_kind or ())),
        tuple(dict.fromkeys(criterion or ())),
        tuple(dict.fromkeys(version_scope or ())),
        tuple(dict.fromkeys(status or ())),
        edition=edition,
        tag_ids=tuple(dict.fromkeys(tag_id or ())),
        tag_slugs=tuple(dict.fromkeys(tag_slug or ())),
        door_opening=door_opening,
        door_orientations=tuple(dict.fromkeys(door_orientation or ())),
        exact_tags=exact_tags,
    )


@get(
    "/export",
    operation_id="records_export",
    responses=responses(400, 401, 403, 422, 503),
    security=[ANONYMOUS],
    opt={**contract(cli=transport_only()), "responses": export_contract()},
    media_type="application/octet-stream",
)
async def export_records(
    services: Services,
    caller: CurrentCaller,
    door_opening: DoorOpening,
    build_kind: FromQuery[list[BuildKind] | None] = None,
    criterion: FromQuery[list[RecordCriterion] | None] = None,
    edition: FromQuery[Edition | None] = None,
    version_scope: FromQuery[list[VersionScope] | None] = None,
    status: FromQuery[list[RecordStatus] | None] = None,
    tag_id: FromQuery[list[int] | None] = None,
    tag_slug: FromQuery[list[str] | None] = None,
    door_orientation: FromQuery[list[DoorOrientationLiteral] | None] = None,
    exact_tags: FromQuery[bool] = False,
    sort: FromQuery[RecordListSort] = RecordListSort.ID,
    file_format: FormatParam = ExportFormat.JSON,
) -> Response[bytes]:
    """Download all matching records results in display order."""
    download = await services.catalogue_exports.records(
        file_format,
        filters=record_filters(
            door_opening,
            build_kind,
            criterion,
            edition,
            version_scope,
            status,
            tag_id,
            tag_slug,
            door_orientation,
            exact_tags,
        ),
        sort=sort,
        context=caller.context(),
    )
    return export_response("records", download)


@get(
    "/{record_id:int}",
    responses=responses(404, 422, 500, 503),
    operation_id="records_get",
    response_headers={"Cache-Control": "private, no-store"},
    dependencies={"records": Provide(get_public_records, sync_to_thread=False)},
    security=[ANONYMOUS, WEB],
    opt=contract(cli=transport_only()),
)
async def get_record(
    record_id: FromPath[int], records: PublicRecords, services: Services, caller: CurrentCaller
) -> RecordView:
    """Return a record's current result, or its retired state with its holder history.

    A record retires when no build competes for it, and keeps its ID and history
    in case a competitor brings it back.
    """
    detail = await records.get(record_id, context=caller.context())
    if detail is None:
        raise RecordNotFoundError(record_id)
    return await BrowserViews(services, caller).record(detail)


@get(
    "/",
    responses=responses(400, 422, 503),
    response_class=ListResponse,
    operation_id="records_list",
    dependencies={"records": Provide(get_public_records, sync_to_thread=False)},
    security=[ANONYMOUS],
    opt=contract(cli=transport_only()),
)
async def list_records(
    records: PublicRecords,
    caller: CurrentCaller,
    door_opening: DoorOpening,
    build_kind: FromQuery[list[BuildKind] | None] = None,
    criterion: FromQuery[list[RecordCriterion] | None] = None,
    edition: FromQuery[Edition | None] = None,
    version_scope: FromQuery[list[VersionScope] | None] = None,
    status: FromQuery[list[RecordStatus] | None] = None,
    tag_id: FromQuery[list[int] | None] = None,
    tag_slug: FromQuery[list[str] | None] = None,
    door_orientation: FromQuery[list[DoorOrientationLiteral] | None] = None,
    exact_tags: FromQuery[bool] = False,
    sort: FromQuery[RecordListSort] = RecordListSort.ID,
    page_size: PageSizeParam = 20,
    offset: OffsetParam = None,
    cursor: CursorParam = None,
) -> Page[PublicRecordSummary]:
    """List current record results with their visible holders.

    Every tag_id and tag_slug must be one of the record's types or restrictions; with exact_tags,
    the record must also have no others. Door opening bounds, shape and orientation keep only
    door records.
    Retired records are not listed; search finds them with `record_state:retired`.
    Door evidence is left out, so it is always null here; read it from the record.
    """
    page = await records.list_page(
        selector=resolve_selector(offset=offset, cursor=cursor),
        sort=sort,
        filters=record_filters(
            door_opening,
            build_kind,
            criterion,
            edition,
            version_scope,
            status,
            tag_id,
            tag_slug,
            door_orientation,
            exact_tags,
        ),
        page_size=page_size,
        context=caller.context(),
    )
    return Page[PublicRecordSummary].from_domain(page)


@get(
    "/categories",
    responses=responses(400, 422, 503),
    response_class=ListResponse,
    operation_id="records_categories",
    dependencies={"records": Provide(get_public_records, sync_to_thread=False)},
    security=[ANONYMOUS],
    opt=contract(cli=transport_only()),
)
async def list_record_categories(
    records: PublicRecords,
    caller: CurrentCaller,
    door_opening: DoorOpening,
    version_scope: FromQuery[VersionScope] = VersionScope.ALL_TIME,
    edition: FromQuery[Edition | None] = None,
    build_kind: FromQuery[list[BuildKind] | None] = None,
    criterion: FromQuery[list[RecordCriterion] | None] = None,
    tag_slug: FromQuery[list[str] | None] = None,
    door_orientation: FromQuery[list[DoorOrientationLiteral] | None] = None,
    exact_tags: FromQuery[bool] = False,
    sort: FromQuery[RecordCategorySort] = RecordCategorySort.CATALOGUE,
    page_size: PageSizeParam = 20,
    offset: OffsetParam = None,
) -> RecordCategoryPage:
    """List record categories with their current records in one version scope, one per criterion.

    Filters work as on the record list. `choices.kinds` ignores the build kind and door opening
    filters, `choices.criteria` the criterion filter, and `choices.door_sizes` the door opening
    filter, so a client can offer the alternatives.
    """
    filters = RecordListFilters(
        edition=edition,
        build_kinds=tuple(dict.fromkeys(build_kind or ())),
        criteria=tuple(dict.fromkeys(criterion or ())),
        tag_slugs=tuple(dict.fromkeys(tag_slug or ())),
        door_opening=door_opening,
        door_orientations=tuple(dict.fromkeys(door_orientation or ())),
        exact_tags=exact_tags,
    )
    page, choices = await records.list_categories(
        version_scope=version_scope,
        selector=PageSelector(offset=offset),
        sort=sort,
        filters=filters,
        page_size=page_size,
        context=caller.context(),
    )
    listing = Page[RecordCategorySummary].from_domain(page)
    return RecordCategoryPage(listing.items, listing.total, listing.next, listing.prev, choices)


@get(
    "/changes",
    responses=responses(400, 422, 503),
    operation_id="records_changes",
    dependencies={"records": Provide(get_public_records, sync_to_thread=False)},
    security=[ANONYMOUS],
    opt=contract(cli=transport_only()),
)
async def list_holder_changes(
    records: PublicRecords,
    caller: CurrentCaller,
    door_opening: DoorOpening,
    version_scope: FromQuery[VersionScope] = VersionScope.ALL_TIME,
    edition: FromQuery[Edition | None] = None,
    build_kind: FromQuery[list[BuildKind] | None] = None,
    criterion: FromQuery[list[RecordCriterion] | None] = None,
    tag_slug: FromQuery[list[str] | None] = None,
    door_orientation: FromQuery[list[DoorOrientationLiteral] | None] = None,
    exact_tags: FromQuery[bool] = False,
    limit: Annotated[int, QueryParameter(ge=1, le=20, description="Maximum number of changes to return.")] = 5,
) -> list[RecordHolderChange]:
    """List the latest changes of live records' holders in one version scope, newest first.

    A change is a publication that adds a holder: a new record, a tie, or a broken record,
    as `kind` says. It carries both sides' first-holder measurements as published; a new
    record has no previous side. Holders that are no longer public are left out of the
    summaries but keep their IDs.
    """
    filters = RecordListFilters(
        edition=edition,
        build_kinds=tuple(dict.fromkeys(build_kind or ())),
        criteria=tuple(dict.fromkeys(criterion or ())),
        tag_slugs=tuple(dict.fromkeys(tag_slug or ())),
        door_opening=door_opening,
        door_orientations=tuple(dict.fromkeys(door_orientation or ())),
        exact_tags=exact_tags,
    )
    return list(
        await records.holder_changes(
            version_scope=version_scope, filters=filters, limit=limit, context=caller.context()
        )
    )


@post(
    "/lookup/door",
    status_code=200,
    operation_id="records_lookup_door",
    responses=responses(400, 422, 503),
    security=[ANONYMOUS],
    opt=contract(cli=transport_only()),
)
async def lookup_door_record(
    data: JSONBody[DoorPointQuery], services: Services, caller: CurrentCaller
) -> DoorPointResult:
    """Rank approved doors at an exact width, height, and depth and reconstruct their dated holder history."""
    return await services.door_record_queries.lookup(data, context=caller.context())


@post(
    "/lookup/door/history",
    status_code=200,
    operation_id="records_door_publication_history",
    responses=responses(400, 422, 503),
    security=[ANONYMOUS],
    opt=contract(cli=transport_only()),
)
async def door_publication_history(
    data: JSONBody[DoorPointQuery], services: Services, caller: CurrentCaller
) -> tuple[PointPublication, ...]:
    """Read changes in published regional results at an opening, oldest first. An empty list means no publications."""
    return await services.door_record_queries.history(data, context=caller.context())


@get(
    "/regions/door",
    response_class=ListResponse,
    operation_id="records_list_door_regions",
    responses=responses(400, 422, 503),
    security=[ANONYMOUS],
    opt=contract(cli=transport_only()),
)
async def list_door_regions(
    services: Services,
    caller: CurrentCaller,
    page_size: PageSizeParam = 20,
    offset: OffsetParam = None,
    cursor: CursorParam = None,
) -> Page[DoorRegionPublication]:
    """List regional door records with their latest attempt and published regions."""
    page = await services.door_record_queries.list_current(
        selector=resolve_selector(offset=offset, cursor=cursor), page_size=page_size, context=caller.context()
    )
    return Page[DoorRegionPublication].from_domain(page)


@post(
    "/regions/door/lookup",
    status_code=200,
    operation_id="records_get_door_regions",
    responses=responses(400, 422, 503),
    security=[ANONYMOUS],
    opt=contract(cli=transport_only()),
)
async def get_door_regions(
    data: JSONBody[DoorRecordQuery], services: Services, caller: CurrentCaller
) -> DoorRegionPublication | None:
    """Read the regional publication for an exact category and criterion. Null means none has been computed."""
    return await services.door_record_queries.current(data, context=caller.context())


@post(
    "/lookup/door/ranges",
    status_code=200,
    responses=responses(400, 422, 503),
    operation_id="records_lookup_door_ranges",
    dependencies={"publications": Provide(get_range_publication, sync_to_thread=False)},
    security=[ANONYMOUS],
    opt=contract(cli=transport_only()),
)
async def lookup_door_ranges(
    data: JSONBody[DoorRangeQuery], publications: RangePublications, caller: CurrentCaller
) -> DoorRangeResult:
    """Find smallest-record width ranges at fixed height and depth.

    Results are live and never published. Unsupported inputs, exhausted limits,
    and timeouts return an analysis status with no awarded ranges.
    """
    return await publications.lookup(data, context=caller.context())


@get(
    "/ranges/door",
    responses=responses(400, 422, 503),
    response_class=ListResponse,
    operation_id="records_list_door_ranges",
    dependencies={"publications": Provide(get_range_publication, sync_to_thread=False)},
    security=[ANONYMOUS],
    opt=contract(cli=transport_only()),
)
async def list_door_ranges(
    publications: RangePublications,
    caller: CurrentCaller,
    orientation: FromQuery[list[DoorOrientationLiteral] | None] = None,
    height: FromQuery[list[Annotated[int, Meta(ge=1, le=2**31 - 1)]] | None] = None,
    depth: FromQuery[list[Annotated[int, Meta(ge=1, le=2**31 - 1)]] | None] = None,
    page_size: PageSizeParam = 20,
    offset: OffsetParam = None,
    sort: FromQuery[ChronologicalSort] = ChronologicalSort.NEWEST,
    cursor: CursorParam = None,
) -> Page[RangeRegistration]:
    """List registered door range queries newest first, with the names of their tags and version."""
    page = await publications.list_page(
        RangeListFilters(tuple(orientation or ()), tuple(height or ()), tuple(depth or ())),
        selector=resolve_selector(offset=offset, cursor=cursor, sort=sort),
        page_size=page_size,
        context=caller.context(),
    )
    return Page[RangeRegistration].from_domain(page)


@get(
    "/ranges/door/{query_id:int}",
    responses=responses(404, 422, 503),
    operation_id="records_get_door_ranges",
    dependencies={"publications": Provide(get_range_publication, sync_to_thread=False)},
    security=[ANONYMOUS],
    opt=contract(cli=transport_only()),
)
async def get_door_ranges(
    query_id: FromPath[int], publications: RangePublications, caller: CurrentCaller
) -> RangePublication:
    """Read a registered query's active publication and latest computation attempt."""
    publication = await publications.get(query_id, context=caller.context())
    if publication is None:
        raise RecordNotFoundError(query_id)
    return publication


@dataclass(frozen=True, slots=True)
class DoorRangeReference:
    query_id: int


@post(
    "/ranges/door",
    status_code=200,
    responses=responses(400, 401, 403, 409, 422, 503),
    operation_id="records_register_door_ranges",
    dependencies={"publications": Provide(get_range_publication, sync_to_thread=False)},
    before_request=reserve_idempotent_before_request,
    guards=[requires(RECORD_ENTRY_REBUILD)],
    security=[SERVICE, WEB_WRITE, DEVICE],
    opt=contract(cli=transport_only(), scopes=("record.entry.rebuild",)),
)
async def register_door_ranges(
    data: JSONBody[DoorRangeQuery], publications: RangePublications, caller: CurrentCaller
) -> DoorRangeReference:
    """Register a query for automatic publication, reusing equivalent registrations.

    Only a new registration queues initial computation. Use refresh to request
    another attempt for an existing query.
    """
    return DoorRangeReference(await publications.register(data, context=caller.context()))


@post(
    "/ranges/door/{query_id:int}/refresh",
    status_code=202,
    responses=responses(400, 401, 403, 404, 409, 422, 503),
    operation_id="records_refresh_door_ranges",
    dependencies={"publications": Provide(get_range_publication, sync_to_thread=False)},
    before_request=reserve_idempotent_before_request,
    guards=[requires(RECORD_ENTRY_REBUILD)],
    security=[SERVICE, WEB_WRITE, DEVICE],
    opt=contract(cli=transport_only(), scopes=("record.entry.rebuild",)),
)
async def refresh_door_ranges(
    query_id: FromPath[int], publications: RangePublications, caller: CurrentCaller
) -> DoorRangeReference:
    """Queue recomputation; the current publication remains readable until replacement."""
    if not await publications.request_refresh(query_id, context=caller.context()):
        raise RecordNotFoundError(query_id)
    return DoorRangeReference(query_id)


@get(
    "/ranges/door/{query_id:int}/at/{width:int}",
    responses=responses(404, 422, 500, 503),
    operation_id="records_get_door_range_point",
    dependencies={"publications": Provide(get_range_publication, sync_to_thread=False)},
    security=[ANONYMOUS],
    opt=contract(cli=transport_only()),
)
async def get_door_range_point(
    query_id: FromPath[int],
    width: Annotated[int, PathParameter(ge=1, le=2**31 - 1)],
    publications: RangePublications,
    caller: CurrentCaller,
) -> PublishedDoorPoint:
    """Read one opening from saved regions, with publication and latest-attempt origin."""
    point = await publications.get_point(query_id, width, context=caller.context())
    if point is None:
        raise RecordNotFoundError(query_id)
    return point


@post(
    "/{record_id:int}/recompute",
    status_code=202,
    responses=responses(401, 403, 404, 409, 422, 503),
    operation_id="records_recompute",
    before_request=reserve_idempotent_before_request,
    guards=[requires(RECORD_ENTRY_INSPECT)],
    security=[SERVICE, WEB_WRITE, DEVICE],
    opt=contract(cli=transport_only(), scopes=("record.entry.inspect",)),
)
async def recompute_record(record_id: FromPath[int], records: Records, caller: CurrentCaller) -> None:
    """Queue every criterion of the record's category for recomputation."""
    if not await records.request_recompute(record_id, context=caller.context()):
        raise RecordNotFoundError(record_id)


@get(
    "/{record_id:int}/inspection",
    responses=responses(401, 403, 404, 422, 503),
    operation_id="records_inspect",
    response_headers={"Cache-Control": "private, no-store"},
    guards=[requires(RECORD_ENTRY_INSPECT)],
    security=[SERVICE, WEB, DEVICE],
    opt=contract(cli=transport_only(), scopes=("record.entry.inspect",)),
)
async def inspect_record(record_id: FromPath[int], records: Records, caller: CurrentCaller) -> RecordInspection:
    """Compute the record from current builds, without publishing, and compare it with its published result."""
    inspection = await records.inspect(record_id, context=caller.context())
    if inspection is None:
        raise RecordNotFoundError(record_id)
    return inspection


@dataclass(frozen=True, slots=True)
class RecomputeRequest:
    kinds: tuple[BuildKind, ...] = (BuildKind.DOOR, BuildKind.EXTENDER)


@post(
    "/recomputes",
    status_code=202,
    responses=responses(400, 401, 403, 409, 422, 503),
    operation_id="records_request_backstop",
    dependencies={"administration": Provide(get_record_administration, sync_to_thread=False)},
    before_request=reserve_idempotent_before_request,
    guards=[requires(RECORD_ENTRY_REBUILD)],
    security=[SERVICE, WEB_WRITE, DEVICE],
    opt=contract(cli=transport_only(), scopes=("record.entry.rebuild",)),
)
async def request_backstop(
    data: JSONBody[RecomputeRequest], administration: RecordAdministration, caller: CurrentCaller
) -> None:
    """Queue a full recompute that reports each difference no pending change explains as drift."""
    await administration.request_backstop(kinds=data.kinds, context=caller.context())


@get(
    "/recompute-queue",
    responses=responses(401, 403, 422, 503),
    operation_id="records_recompute_queue",
    response_headers={"Cache-Control": "private, no-store"},
    guards=[requires(RECORD_ENTRY_INSPECT)],
    security=[SERVICE, WEB, DEVICE],
    opt=contract(cli=transport_only(), scopes=("record.entry.inspect",)),
)
async def recompute_queue(
    records: Records,
    caller: CurrentCaller,
    sort: FromQuery[ChronologicalSort] = ChronologicalSort.OLDEST,
    offset: OffsetParam = None,
    cursor: CursorParam = None,
    page_size: PageSizeParam = 20,
) -> Page[RecomputeItem]:
    """List pending and failed recompute requests, oldest first, with each one's last error."""
    return Page.from_domain(
        await records.recompute_queue(
            selector=resolve_selector(offset=offset, cursor=cursor, sort=sort),
            page_size=page_size,
            context=caller.context(),
        )
    )


@get(
    "/drift",
    responses=responses(400, 401, 403, 422, 503),
    operation_id="records_drift",
    response_headers={"Cache-Control": "private, no-store"},
    guards=[requires(RECORD_ENTRY_INSPECT)],
    security=[SERVICE, WEB, DEVICE],
    opt=contract(cli=transport_only(), scopes=("record.entry.inspect",)),
)
async def list_drift(
    records: Records,
    caller: CurrentCaller,
    page_size: PageSizeParam = 20,
    offset: OffsetParam = None,
    sort: FromQuery[ChronologicalSort] = ChronologicalSort.NEWEST,
    cursor: CursorParam = None,
) -> Page[RecordDrift]:
    """List records the backstop changed although no queued change explained it, newest first.

    Each entry means the affected-set calculation missed a case.
    """
    selector = resolve_selector(offset=offset, cursor=cursor, sort=sort)
    page = await records.drift(selector=selector, page_size=page_size, context=caller.context())
    return Page[RecordDrift].from_domain(page)


router = Router(
    dependencies={
        "records": Provide(get_records, sync_to_thread=False),
        "door_opening": Provide(door_opening_filter, sync_to_thread=False),
    },
    path="/records",
    tags=["records"],
    route_handlers=[
        export_records,
        get_record,
        list_records,
        list_record_categories,
        list_holder_changes,
        lookup_door_record,
        door_publication_history,
        list_door_regions,
        get_door_regions,
        lookup_door_ranges,
        list_door_ranges,
        get_door_ranges,
        register_door_ranges,
        refresh_door_ranges,
        get_door_range_point,
        recompute_record,
        inspect_record,
        request_backstop,
        recompute_queue,
        list_drift,
    ],
)
