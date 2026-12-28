"""Computed record read routes."""

from dataclasses import dataclass, replace
from dataclasses import field as dataclass_field
from datetime import datetime
from typing import Annotated

from litestar import Request, Router, get, post, put
from litestar.di import NamedDependency, Provide
from litestar.params import FromPath, FromQuery, JSONBody, PathParameter, QueryParameter
from litestar.response import Stream
from msgspec import Meta
from pydantic import RootModel, SkipValidation

from squid.api.contract import (
    ANONYMOUS,
    DEVICE,
    SERVICE,
    WEB,
    WEB_WRITE,
    browser_only,
    contract,
    deprecated_route,
    transport_only,
)
from squid.api.dependencies import (
    Application,
    CurrentCaller,
    PublicRecords,
    RangePublications,
    RecordAdministration,
    Records,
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
from squid.api.v1.catalogue_parameters import Measurements, measurement_bounds
from squid.api.v1.schemas.builds import DoorOpening, door_opening_filter
from squid.api.validation import request_instant
from squid.core.builds.application.queries import MeasuredBuilds
from squid.core.builds.domain import (
    AttachmentKind,
    DoorOpeningFilter,
    DoorOrientationLiteral,
    DoorTypeLiteral,
    ExtenderDirectionLiteral,
)
from squid.core.door_ranges.application.analysis import DoorRangeQuery, DoorRangeResult
from squid.core.door_ranges.application.points import PublishedDoorPoint
from squid.core.door_ranges.application.ports import RangeListFilters
from squid.core.door_ranges.application.snapshots import RangePublication, RangeRegistration
from squid.core.errors import ErrorCode, ValidationError
from squid.core.exports import ExportFormat
from squid.core.filters import MatchMode, SetMatchMode
from squid.core.pagination import ChronologicalSort
from squid.core.permissions.domain.catalogue import ACCOUNT_SELF_READ, RECORD_ENTRY_INSPECT, RECORD_ENTRY_REBUILD
from squid.core.records.application.doors.any_opening import OpeningRecordDetail, OpeningRecordQuery, OpeningRecords
from squid.core.records.application.doors.live import DoorRecordQuery
from squid.core.records.application.doors.queries import DoorPointQuery, DoorPointResult
from squid.core.records.application.doors.region_publications import (
    DoorRegionPublication,
    PointPublication,
)
from squid.core.records.application.inspection import RecomputeItem, RecordDrift, RecordInspection
from squid.core.records.application.read_models import (
    PublicRecordSummary,
    PublicSpanRecord,
    RecordCategoryChoices,
    RecordEditionReleases,
    RecordGrouping,
    RecordHolderChange,
    RecordListFilters,
    RecordListSort,
    RecordReleaseAlias,
    RecordVariants,
    SpanRecordLink,
)
from squid.core.records.application.results import RecordStatus
from squid.core.records.domain import BuildKind, RecordCriterion, RecordVersionShortcut
from squid.core.records.errors import RecordNotFoundError
from squid.core.validation import FieldErrorCode, SimpleIssue
from squid.core.versions.domain import Edition

RecordVersionParam = Annotated[
    str,
    QueryParameter(
        description="Results for all_time, a release number such as 1.21.5, a release ID, or an alias such as up_to_date. See /v1/records/versions."
    ),
]
RecordFilters = NamedDependency[SkipValidation[RecordListFilters]]


@dataclass
class RecordListPage:
    """One page of records.

    `start` is the zero-based position of the first item and `pages` the number of pages at this
    page size; both are null for cursor pages. `spans` maps a series ID to its records that cover
    many sizes.
    """

    items: list[PublicRecordSummary]
    total: int
    next: PageAnchor | None
    prev: PageAnchor | None
    start: int | None
    pages: int | None
    spans: dict[int, tuple[SpanRecordLink, ...]]


def record_filters(
    door_opening: DoorOpening,
    version_scope: Annotated[
        RecordVersionShortcut,
        QueryParameter(description="Default results scope when version is omitted."),
    ] = RecordVersionShortcut.ALL_TIME,
    build_kind: Annotated[
        list[BuildKind] | None,
        QueryParameter(
            description="Build kind recognized by record rules, for example door. Repeat build_kind to match any selected kind."
        ),
    ] = None,
    edition: FromQuery[Edition | None] = None,
    tag_id: FromQuery[list[int] | None] = None,
    tag_slug: FromQuery[list[str] | None] = None,
    door_orientation: FromQuery[list[DoorTypeLiteral] | None] = None,
    extender_direction: FromQuery[list[ExtenderDirectionLiteral] | None] = None,
    pattern_match: FromQuery[SetMatchMode] = SetMatchMode.ANY,
    pattern_slug: FromQuery[list[str] | None] = None,
    restriction_slug: FromQuery[list[str] | None] = None,
    restriction_match: FromQuery[SetMatchMode] = SetMatchMode.ALL,
    has: Annotated[
        list[AttachmentKind] | None,
        QueryParameter(description="Media a current holder build must have. Repeat the field to require several."),
    ] = None,
    creator_name_id: FromQuery[list[Annotated[int, Meta(ge=1)]] | None] = None,
    creator_match: FromQuery[SetMatchMode] = SetMatchMode.ANY,
    version: Annotated[
        str | None,
        QueryParameter(
            description="Results for all_time, a release number such as 1.21.5, a release ID, or an alias such as up_to_date. Overrides version_scope. See /v1/records/versions."
        ),
    ] = None,
    tag_match: FromQuery[MatchMode] = MatchMode.ALL,
    *,
    measurements: Measurements,
) -> RecordListFilters:
    return RecordListFilters(
        version_scope=version_scope,
        build_kinds=tuple(dict.fromkeys(build_kind or ())),
        edition=edition,
        tag_ids=tuple(dict.fromkeys(tag_id or ())),
        tag_slugs=tuple(dict.fromkeys(tag_slug or ())),
        door_opening=door_opening,
        door_orientations=tuple(dict.fromkeys(door_orientation or ())),
        extender_directions=tuple(dict.fromkeys(extender_direction or ())),
        pattern_match=pattern_match,
        pattern_slugs=tuple(dict.fromkeys(pattern_slug or ())),
        restriction_slugs=tuple(dict.fromkeys(restriction_slug or ())),
        restriction_match=restriction_match,
        creator_name_ids=tuple(dict.fromkeys(creator_name_id or ())),
        creator_match=creator_match,
        tag_match=tag_match,
        measurements=measurements,
        attachments=tuple(dict.fromkeys(has or ())),
        version=version,
    )


def record_category_filters(
    filters: RecordFilters,
    criterion: FromQuery[list[RecordCriterion] | None] = None,
) -> RecordListFilters:
    return replace(filters, criteria=tuple(dict.fromkeys(criterion or ())))


@get(
    "/export",
    operation_id="records_export",
    responses=responses(400, 401, 403, 422, 429, 503),
    security=[ANONYMOUS],
    opt={**contract(cli=transport_only()), "responses": export_contract()},
    media_type="application/octet-stream",
)
async def export_records(
    application: Application,
    request: Request,
    caller: CurrentCaller,
    category_filters: RecordFilters,
    status: FromQuery[list[RecordStatus] | None] = None,
    sort: FromQuery[RecordListSort] = RecordListSort.ID,
    file_format: FormatParam = ExportFormat.JSON,
) -> Stream:
    """Download all matching records results in display order."""
    download = await application.catalogue_exports.records(
        file_format,
        filters=replace(category_filters, statuses=tuple(dict.fromkeys(status or ()))),
        sort=sort,
    )
    return export_response(request, "records", download)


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
    request: Request,
    record_id: FromPath[int],
    records: PublicRecords,
    application: Application,
    caller: CurrentCaller,
    version: RecordVersionParam = RecordVersionShortcut.ALL_TIME,
    at: FromQuery[datetime | None] = None,
    as_published_at: FromQuery[datetime | None] = None,
) -> RecordView:
    """Return a record in one scope, as current, reconstructed at `at`, or as Squid showed it at `as_published_at`.

    `version` is `all_time`, a release number, a version ID or an alias such as `up_to_date`. A scope
    without holders keeps the history of who held it.
    """
    _check_moments(at, as_published_at)
    detail = await records.get(record_id, version=version, at=at, as_published_at=as_published_at)
    if detail is None:
        raise RecordNotFoundError(record_id)
    return await BrowserViews(application, caller).record(detail, version, request)


@get(
    "/{record_id:int}/summary",
    responses=responses(404, 422, 503),
    operation_id="records_summary_get",
    dependencies={"records": Provide(get_public_records, sync_to_thread=False)},
    security=[ANONYMOUS, WEB],
    opt=contract(cli=transport_only()),
)
async def get_record_summary(
    record_id: FromPath[int], records: PublicRecords, version: RecordVersionParam = RecordVersionShortcut.ALL_TIME
) -> PublicRecordSummary:
    """Return a record in one scope as listings show it, such as for a link preview.

    Retired records, which listings leave out, answer 404.
    """
    summary = await records.summary(record_id, version=version)
    if summary is None:
        raise RecordNotFoundError(record_id)
    return summary


@get(
    "/spans/{record_id:int}",
    responses=responses(404, 422, 503),
    operation_id="records_span_get",
    dependencies={"records": Provide(get_public_records, sync_to_thread=False)},
    security=[ANONYMOUS, WEB],
    opt=contract(cli=transport_only()),
)
async def get_span_record(record_id: FromPath[int], records: PublicRecords) -> PublicSpanRecord:
    """Return a smallest-door record that covers many openings, such as every 3 high door.

    These records have their own IDs, listed as `spans` on the records of single openings.
    """
    record = await records.span(record_id)
    if record is None:
        raise RecordNotFoundError(record_id)
    return record


@get(
    "/{record_id:int}/competitors",
    responses=responses(404, 422, 503),
    operation_id="records_competitors",
    dependencies={"records": Provide(get_public_records, sync_to_thread=False)},
    security=[ANONYMOUS, WEB],
    opt=contract(cli=transport_only()),
)
async def list_record_competitors(
    record_id: FromPath[int], records: PublicRecords, version: RecordVersionParam = RecordVersionShortcut.ALL_TIME
) -> MeasuredBuilds:
    """List the volume and time of the builds a record compares, holders included."""
    competitors = await records.competitors(record_id, version=version)
    if competitors is None:
        raise RecordNotFoundError(record_id)
    return competitors


@get(
    "/{record_id:int}/variants",
    responses=responses(404, 422, 503),
    operation_id="records_variants",
    dependencies={"records": Provide(get_public_records, sync_to_thread=False)},
    security=[ANONYMOUS, WEB],
    opt=contract(cli=transport_only()),
)
async def get_record_variants(
    record_id: FromPath[int], records: PublicRecords, version: RecordVersionParam = RecordVersionShortcut.ALL_TIME
) -> RecordVariants:
    """List the records at another size, door type, pattern or restriction, changing one at a time."""
    variants = await records.variants(record_id, version=version)
    if variants is None:
        raise RecordNotFoundError(record_id)
    return variants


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
    category_filters: RecordFilters,
    q: Annotated[str, QueryParameter(max_length=1_000)] = "",
    status: FromQuery[list[RecordStatus] | None] = None,
    sort: FromQuery[RecordListSort] = RecordListSort.ID,
    group_by: Annotated[
        RecordGrouping | None,
        QueryParameter(
            description="Keep each category's or series' records together and on one page. Excludes cursor."
        ),
    ] = None,
    page_size: PageSizeParam = 20,
    offset: OffsetParam = None,
    cursor: CursorParam = None,
) -> RecordListPage:
    """List current record results with their visible holders.

    By default every selected tag must match. With tag_match=any, one suffices. Tags match patterns and restrictions
    on the record and showcase tags on current holders' builds. pattern_match compares pattern_slug with the
    category's patterns, and restriction_match compares restriction_slug with its restrictions. creator_match compares
    creator_name_id with the credits on one current holder build. Each accepts any, all, or exact; restrictions
    default to all and the others to any. Under any and all a stronger tier of a chosen restriction also matches.
    restriction_match=exact without restriction_slug keeps categories without restrictions.
    One current holder build must satisfy all measurement bounds and have all media in `has`.
    An opening or door orientation keeps only door records.
    Retired records are not listed; search finds them with `record_state:retired`.
    Door evidence is left out, so it is always null here; read it from the record.

    With group_by, a group goes on the page its first record falls in, so a page holds about
    page_size records and `start` says where it begins. Groups follow the sort by their first
    record, but in catalogue order, series with equally many restrictions go by how many records
    they have. Inside a group, smaller sizes come first, then criteria in order. Grouped by series,
    `spans` maps a `series_id` to its records that cover many sizes, such as every 3 high door,
    unless a filter depends on the holders.
    """
    if group_by is not None and cursor is not None:
        msg = "group_by and cursor cannot be combined"
        raise ValidationError(
            msg,
            code=ErrorCode.INVALID_QUERY,
            issues=tuple(
                SimpleIssue(field=f"/query/{key}", code=FieldErrorCode.INCOMPATIBLE_FIELDS)
                for key in ("group_by", "cursor")
            ),
        )
    page = await records.list_page(
        selector=resolve_selector(offset=offset, cursor=cursor),
        sort=sort,
        filters=replace(category_filters, query=q.strip(), statuses=tuple(dict.fromkeys(status or ()))),
        page_size=page_size,
        group_by=group_by,
    )
    return RecordListPage(
        list(page.items),
        page.total,
        None if page.next is None else PageAnchor.from_domain(page.next),
        None if page.prev is None else PageAnchor.from_domain(page.prev),
        page.start,
        page.pages,
        dict(page.spans),
    )


@get(
    "/choices",
    responses=responses(400, 422, 503),
    operation_id="records_choices",
    dependencies={"records": Provide(get_public_records, sync_to_thread=False)},
    security=[ANONYMOUS],
    opt=contract(cli=transport_only()),
)
async def get_record_choices(
    records: PublicRecords,
    caller: CurrentCaller,
    category_filters: RecordFilters,
) -> RecordCategoryChoices:
    """List what `/records` with the same filters could be narrowed to.

    Each list ignores its own filter, so picking one option keeps the others offered.
    """
    return await records.choices(filters=category_filters)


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
    category_filters: RecordFilters,
    limit: Annotated[int, QueryParameter(ge=1, le=20, description="Maximum number of changes to return.")] = 5,
) -> list[RecordHolderChange]:
    """List the latest changes of live records' holders in one release or across all releases, newest first.

    A change is a publication that adds a holder: a new record, a tie, or a broken record,
    as `kind` says. It carries both sides' first-holder measurements as published; a new
    record has no previous side. Holders that are no longer public are left out of the
    summaries but keep their IDs.
    """
    return list(await records.holder_changes(filters=category_filters, limit=limit))


@get(
    "/versions",
    responses=responses(422, 503),
    operation_id="records_versions",
    dependencies={"records": Provide(get_public_records, sync_to_thread=False)},
    security=[ANONYMOUS],
    opt=contract(cli=transport_only()),
)
async def list_record_versions(records: PublicRecords, caller: CurrentCaller) -> tuple[RecordEditionReleases, ...]:
    """List release aliases and which releases have published records or stored results."""
    return await records.releases()


@dataclass
class SetRecordVersionAlias:
    version_id: Annotated[int, Meta(ge=1, le=32767)]


@put(
    "/versions/aliases/{name:str}",
    status_code=200,
    responses=responses(400, 401, 403, 404, 422, 503),
    operation_id="records_set_version_alias",
    dependencies={"administration": Provide(get_record_administration, sync_to_thread=False)},
    before_request=reserve_idempotent_before_request,
    guards=[requires(RECORD_ENTRY_REBUILD)],
    security=[SERVICE, WEB_WRITE, DEVICE],
    opt=contract(cli=transport_only(), scopes=("record.entry.rebuild",)),
)
async def set_record_version_alias(
    name: FromPath[str],
    data: JSONBody[SetRecordVersionAlias],
    administration: RecordAdministration,
    caller: CurrentCaller,
    edition: FromQuery[Edition] = "Java",
) -> RecordReleaseAlias:
    """Assign or move a custom alias for an edition."""
    return await administration.set_version_alias(edition, name, data.version_id)


def _check_moments(at: datetime | None, as_published_at: datetime | None) -> None:
    if at is not None and as_published_at is not None:
        raise ValidationError(context={"reason": "result_lookup_accepts_one_timestamp"})
    for moment in (at, as_published_at):
        if moment is not None:
            if moment.utcoffset() is None:
                raise ValidationError(context={"reason": "result_lookup_requires_timezone"})
            request_instant(moment)


class LiveRecordLookup(RootModel[DoorPointQuery | DoorRangeQuery]):
    """An opening selects point results. A height selects a width range."""


class PublishedRecordLookup(RootModel[DoorPointQuery | DoorRecordQuery]):
    """An opening selects award history. Filters alone select the regional publication."""


@post(
    "/lookup",
    status_code=200,
    operation_id="records_lookup",
    responses=responses(400, 422, 503),
    security=[ANONYMOUS],
    opt=contract(cli=transport_only()),
)
async def lookup_record(
    data: JSONBody[LiveRecordLookup], application: Application, caller: CurrentCaller
) -> DoorPointResult | DoorRangeResult:
    """Calculate live door records. Supply an opening for one record or a height and optional width bounds for a range."""
    if isinstance(data.root, DoorPointQuery):
        return await application.door_record_queries.lookup(data.root)
    return await application.range_publication.lookup(data.root)


@get(
    "/openings",
    responses=responses(400, 422, 503),
    operation_id="records_openings_list",
    security=[ANONYMOUS],
    opt=contract(cli=transport_only()),
)
async def list_opening_records(
    application: Application, caller: CurrentCaller, category_filters: RecordFilters
) -> OpeningRecords:
    """Calculate the door records a listing's filters name at one opening, saved or not.

    Filters that depend on published results, such as creators and measurements, give an empty list.
    """
    return await application.opening_records.listing(category_filters)


@dataclass(kw_only=True)
class OpeningRecordInput:
    """One door record at one opening, by its category's tags."""

    opening: str
    pattern_slug: Annotated[list[str], Meta(min_length=1, max_length=64)]
    restriction_slug: Annotated[list[str], Meta(max_length=64)] = dataclass_field(default_factory=list)
    door_orientation: DoorTypeLiteral = "Door"
    edition: Edition = "Java"
    criterion: RecordCriterion = RecordCriterion.SMALLEST
    version: str = RecordVersionShortcut.ALL_TIME

    def to_query(self) -> OpeningRecordQuery:
        return OpeningRecordQuery(
            opening=DoorOpeningFilter.parse_one(self.opening),
            pattern_slugs=tuple(dict.fromkeys(self.pattern_slug)),
            restriction_slugs=tuple(dict.fromkeys(self.restriction_slug)),
            door_type=self.door_orientation,
            edition=self.edition,
            criterion=self.criterion,
            version=self.version,
        )


@get(
    "/openings/record",
    responses=responses(400, 404, 422, 503),
    operation_id="records_opening_get",
    response_headers={"Cache-Control": "private, no-store"},
    security=[ANONYMOUS, WEB],
    opt=contract(cli=transport_only()),
)
async def get_opening_record(
    application: Application,
    caller: CurrentCaller,
    opening: Annotated[str, QueryParameter(description="One opening, such as 5x3 or 5x3x2.")],
    pattern_slug: Annotated[list[str], QueryParameter(description="Every pattern of the category.", max_items=64)],
    restriction_slug: Annotated[
        list[str] | None, QueryParameter(description="Every restriction of the category.", max_items=64)
    ] = None,
    door_orientation: FromQuery[DoorTypeLiteral] = "Door",
    edition: FromQuery[Edition] = "Java",
    criterion: FromQuery[RecordCriterion] = RecordCriterion.SMALLEST,
    version: RecordVersionParam = RecordVersionShortcut.ALL_TIME,
) -> OpeningRecordDetail:
    """Calculate a door record at any opening, saved or not, with what surrounds it."""
    query = OpeningRecordInput(
        opening=opening,
        pattern_slug=pattern_slug,
        restriction_slug=restriction_slug or [],
        door_orientation=door_orientation,
        edition=edition,
        criterion=criterion,
        version=version,
    ).to_query()
    return await BrowserViews(application, caller).opening_record(await application.opening_records.get(query), version)


@dataclass
class SavedOpeningRecord:
    record_id: int


@post(
    "/openings",
    status_code=200,
    responses=responses(400, 401, 403, 404, 422, 429, 503),
    operation_id="records_opening_save",
    before_request=reserve_idempotent_before_request,
    guards=[requires(ACCOUNT_SELF_READ)],
    security=[WEB_WRITE],
    opt=contract(cli=browser_only()),
)
async def save_opening_record(
    data: JSONBody[OpeningRecordInput], records: Records, caller: CurrentCaller
) -> SavedOpeningRecord:
    """Keep a door record from now on, so that it can be followed.

    Each account may save a limited number per day. Saving a record Squid already keeps returns it.
    """
    return SavedOpeningRecord(await records.save_opening(data.to_query()))


@post(
    "/lookup/published",
    status_code=200,
    operation_id="records_lookup_published",
    responses=responses(400, 422, 503),
    security=[ANONYMOUS],
    opt=contract(cli=transport_only()),
)
async def lookup_published_record(
    data: JSONBody[PublishedRecordLookup], application: Application, caller: CurrentCaller
) -> DoorRegionPublication | tuple[PointPublication, ...] | None:
    """Read the regional publication, or supply an opening for its published award history, oldest first."""
    if isinstance(data.root, DoorPointQuery):
        return await application.door_record_queries.history(data.root)
    return await application.door_record_queries.current(data.root)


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
    publication = await publications.get(query_id)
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
    return DoorRangeReference(await publications.register(data))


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
    if not await publications.request_refresh(query_id):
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
    point = await publications.get_point(query_id, width)
    if point is None:
        raise RecordNotFoundError(query_id)
    return point


@post(
    "/{record_id:int}/recomputations",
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
    if not await records.request_recompute(record_id):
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
async def inspect_record(
    record_id: FromPath[int],
    records: Records,
    caller: CurrentCaller,
    version: RecordVersionParam = RecordVersionShortcut.ALL_TIME,
) -> RecordInspection:
    """Compute the record in one scope from current builds, without publishing, and compare it with what is published.

    `version` is `all_time`, a release number, a version ID or an alias such as `up_to_date`.
    """
    inspection = await records.inspect(record_id, version=version)
    if inspection is None:
        raise RecordNotFoundError(record_id)
    return inspection


@dataclass(frozen=True, slots=True)
class RecomputeRequest:
    kinds: tuple[BuildKind, ...] = tuple(BuildKind)


@post(
    "/recomputations",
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
    await administration.request_backstop(kinds=data.kinds)


@get(
    "/recomputations",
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
            selector=resolve_selector(offset=offset, cursor=cursor, sort=sort), page_size=page_size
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
    page = await records.drift(selector=selector, page_size=page_size)
    return Page[RecordDrift].from_domain(page)


router = Router(
    dependencies={
        "records": Provide(get_records, sync_to_thread=False),
        "category_filters": Provide(record_category_filters, sync_to_thread=False),
        "filters": Provide(record_filters, sync_to_thread=False),
        "door_opening": Provide(door_opening_filter, sync_to_thread=False),
        "measurements": Provide(measurement_bounds, sync_to_thread=False),
    },
    path="/records",
    tags=["records"],
    route_handlers=[
        export_records,
        get_record,
        get_record_summary,
        get_span_record,
        list_record_competitors,
        get_record_variants,
        list_records,
        get_record_choices,
        list_holder_changes,
        list_record_versions,
        set_record_version_alias,
        lookup_record,
        lookup_published_record,
        list_opening_records,
        get_opening_record,
        save_opening_record,
        list_door_ranges,
        get_door_ranges,
        register_door_ranges,
        refresh_door_ranges,
        get_door_range_point,
        recompute_record,
        inspect_record,
        request_backstop,
        recompute_queue,
        deprecated_route("/{record_id:int}/recompute", recompute_record),
        deprecated_route("/recomputes", request_backstop),
        deprecated_route("/recompute-queue", recompute_queue),
        list_drift,
    ],
)
