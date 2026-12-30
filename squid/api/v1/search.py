"""Search discovery and cross-resource matching routes."""

import logging
from collections.abc import Sequence
from typing import Annotated

from litestar import Request, Router, get
from litestar.di import Provide
from litestar.params import QueryParameter
from litestar.response import Stream

from squid.api.contract import ANONYMOUS, contract, transport_only
from squid.api.dependencies import Application, BuildQueries, CurrentCaller, Search, get_build_queries, get_search
from squid.api.errors import responses
from squid.api.exports import FormatParam, export_contract, export_response
from squid.api.pagination import ListResponse, OffsetParam, PageAnchor, PageSizeParam
from squid.api.v1.catalogue_parameters import BlockBound, LenientParam, TickBound
from squid.api.v1.schemas.search import (
    BuildSearchResult,
    MetadataSearchEntry,
    MetadataSearchResult,
    MultiSizeSearchEntry,
    MultiSizeSearchResult,
    RecordSearchEntry,
    RecordSearchResult,
    SearchCounts,
    SearchField,
    SearchFilter,
    SearchHistogram,
    SearchResult,
    SearchResultPage,
    SearchSuggestions,
    search_node,
)
from squid.core.builds.application import BuildQueryService, PublicBuildSummary
from squid.core.catalogue.domain.baseline import baseline_search_option
from squid.core.errors import DataIntegrityError, ValidationError
from squid.core.exports import ExportFormat
from squid.core.pagination import InvalidPageCursorError
from squid.core.search.application.results import SearchHit
from squid.core.search.domain import RecordReference, SearchMode, SearchRequest, SearchScope, SearchSort
from squid.core.search.domain.models import HistogramField, SearchRange

logger = logging.getLogger(__name__)

# Public search always restricts results to approved builds. This separate filter
# also applies when the query itself asks for another status.
PUBLIC_SEARCH_STATUSES = frozenset({"approved"})


SearchSortParam = Annotated[
    str | None,
    QueryParameter(
        max_length=80, description="Use a sortable field from /v1/search/fields. Prefix it with - for descending order."
    ),
]


def search_request(
    q: Annotated[str, QueryParameter(max_length=1_000)],
    search_scope: Annotated[SearchScope, QueryParameter(name="scope")] = SearchScope.ALL,
    sort: SearchSortParam = None,
    group_by_build: Annotated[
        bool, QueryParameter(description="Combine matching records and builds before pagination.")
    ] = False,
    width_min: BlockBound = None,
    width_max: BlockBound = None,
    opening_time_min: TickBound = None,
    opening_time_max: TickBound = None,
    page_size: int = 50,
    offset: int = 0,
    *,
    lenient: bool = False,
    counts: bool = False,
    distributions: tuple[HistogramField, ...] = (),
    collapse_variants: bool = False,
    variants_of: str | None = None,
) -> SearchRequest:
    return SearchRequest(
        query=q,
        include_counts=counts,
        distributions=distributions,
        ranges=tuple(
            control
            for control in (
                SearchRange("width", width_min, width_max),
                SearchRange("opening_time", opening_time_min, opening_time_max),
            )
            if control.lower is not None or control.upper is not None
        ),
        scope=search_scope,
        mode=SearchMode.LEXICAL,
        page_size=page_size,
        offset=offset or 0,
        sort=SearchSort.parse(sort),
        visible_statuses=PUBLIC_SEARCH_STATUSES,
        group_by_build=group_by_build,
        lenient=lenient,
        collapse_variants=collapse_variants,
        variants_of=None if variants_of is None else RecordReference.parse(variants_of),
    )


@get(
    "/export",
    operation_id="search_export",
    responses=responses(400, 401, 403, 422, 429, 503),
    security=[ANONYMOUS],
    opt={**contract(cli=transport_only()), "responses": export_contract()},
    media_type="application/octet-stream",
)
async def export_search(
    application: Application,
    request: Request,
    caller: CurrentCaller,
    q: Annotated[str, QueryParameter(max_length=1_000)],
    search_scope: Annotated[SearchScope, QueryParameter(name="scope")] = SearchScope.ALL,
    sort: SearchSortParam = None,
    group_by_build: Annotated[
        bool, QueryParameter(description="Combine matching records and builds before pagination.")
    ] = False,
    width_min: BlockBound = None,
    width_max: BlockBound = None,
    opening_time_min: TickBound = None,
    opening_time_max: TickBound = None,
    file_format: FormatParam = ExportFormat.JSON,
    lenient: LenientParam = False,
) -> Stream:
    """Download the complete browsable search result in display order, including grouped matches.

    Relevance searches use the same ranked candidate pool as the search screen.
    """
    query = search_request(
        q, search_scope, sort, group_by_build, width_min, width_max, opening_time_min, opening_time_max, lenient=lenient
    )
    download = await application.catalogue_exports.search(file_format, query)
    return export_response(request, "search", download)


@get(
    "/fields",
    responses=responses(503),
    operation_id="search_fields_list",
    security=[ANONYMOUS],
    opt=contract(cli=transport_only()),
)
async def list_search_fields(search_service: Search) -> list[SearchField]:
    """List the fields queries can use."""
    registry = await search_service.fields()
    return [SearchField.from_domain(field) for field in registry.definitions]


@get(
    "/suggest",
    responses=responses(400, 422, 503),
    operation_id="search_terms_suggest",
    security=[ANONYMOUS],
    opt=contract(cli=transport_only()),
)
async def suggest_terms(
    search_service: Search,
    q: Annotated[str, QueryParameter(max_length=1_000)],
    limit: Annotated[int, QueryParameter(ge=1, le=25)] = 5,
) -> SearchSuggestions:
    """Suggest indexed terms completing a valid query."""
    return SearchSuggestions(suggestions=list(await search_service.suggest(q, limit=limit)))


async def require_offset_search(request: Request) -> None:
    if "cursor" in request.query_params:
        raise InvalidPageCursorError


@get(
    "/",
    responses=responses(400, 422, 503),
    response_class=ListResponse,
    operation_id="search_execute",
    before_request=require_offset_search,
    security=[ANONYMOUS],
    opt=contract(cli=transport_only()),
)
async def search(
    caller: CurrentCaller,
    search_service: Search,
    build_queries: BuildQueries,
    q: Annotated[str, QueryParameter(max_length=1_000)],
    search_scope: Annotated[SearchScope, QueryParameter(name="scope")] = SearchScope.ALL,
    sort: SearchSortParam = None,
    page_size: PageSizeParam = 20,
    offset: OffsetParam = None,
    group_by_build: Annotated[
        bool, QueryParameter(description="Combine matching records and builds before pagination.")
    ] = False,
    distributions: Annotated[
        str | None,
        QueryParameter(description="Comma-separated histogram fields: width (blocks), opening_time (game ticks)."),
    ] = None,
    width_min: BlockBound = None,
    width_max: BlockBound = None,
    opening_time_min: TickBound = None,
    opening_time_max: TickBound = None,
    counts: Annotated[
        bool, QueryParameter(description="Also count the matches in every scope, for scope tabs.")
    ] = False,
    lenient: LenientParam = False,
    collapse_variants: Annotated[
        bool,
        QueryParameter(
            description="In relevance order, show records that differ only in restrictions or release as one result."
        ),
    ] = False,
    variants_of: Annotated[
        str | None,
        QueryParameter(
            max_length=30,
            description="Keep only a record, such as record:12 or span:12, and those differing from it in restrictions or release.",
        ),
    ] = None,
) -> SearchResultPage:
    """Match builds, computed records, and tag entries in one ranked page. Follow pages with the returned offset. Search rejects cursors."""
    fields: list[HistogramField] = []
    if distributions is not None:
        for field in distributions.split(","):
            if field != "width" and field != "opening_time":
                msg = "distributions accepts width and opening_time"
                raise ValidationError(msg)
            if field not in fields:
                fields.append(field)
    request = search_request(
        q,
        search_scope,
        sort,
        group_by_build,
        width_min,
        width_max,
        opening_time_min,
        opening_time_max,
        page_size,
        offset or 0,
        lenient=lenient,
        counts=counts,
        distributions=tuple(fields),
        collapse_variants=collapse_variants,
        variants_of=variants_of,
    )
    result = await search_service.search(request)
    builds = await hydrate_builds(build_queries, result.hits)
    items: list[SearchResult] = []
    for hit in result.hits:
        match hit.resource_kind:
            case "build":
                build = builds.get(build_hit_id(hit.source_id))
                # Dropped rather than rendered from the projection: a hit without an authoritative
                # row means the index is stale, and hydrate_builds has already raised the alarm.
                if build is not None:
                    items.append(
                        BuildSearchResult(
                            score=hit.score,
                            build=build,
                            grouped=group_by_build,
                            records=[RecordSearchEntry.from_domain(record) for record in hit.records],
                            matches=list(hit.matches),
                            evidence=list(hit.evidence.matches),
                        )
                    )
            case "record":
                items.append(RecordSearchResult(score=hit.score, record=RecordSearchEntry.from_domain(hit)))
            case "span":
                items.append(MultiSizeSearchResult(score=hit.score, span=MultiSizeSearchEntry.from_domain(hit)))
            case "metadata":
                items.append(
                    MetadataSearchResult(
                        score=hit.score,
                        metadata=MetadataSearchEntry.from_domain(hit),
                        matches=list(hit.matches),
                        evidence=list(hit.evidence.matches),
                    )
                )
    histograms = None
    if result.distributions is not None:
        histograms = {
            field: SearchHistogram(bins=[{"from": lo, "to": hi, "count": count} for lo, hi, count in values])
            for field, values in result.distributions.items()
        }
    return SearchResultPage(
        title_baseline=baseline_search_option(),
        distributions=histograms,
        items=items,
        total=result.total,
        total_is_bounded=result.total_is_bounded,
        next=PageAnchor.from_domain(result.next) if result.next is not None else None,
        prev=PageAnchor.from_domain(result.prev) if result.prev is not None else None,
        normalized_query=result.query.normalized,
        expression=search_node(result.query.expression) if result.query.expression is not None else None,
        filters=[SearchFilter.from_domain(clause) for clause in result.clauses],
        counts=SearchCounts.from_domain(result.counts) if result.counts is not None else None,
    )


def build_hit_id(source_id: str) -> int:
    """Parse the build ID stored in a search hit.

    An invalid ID raises DataIntegrityError because it indicates a broken search
    index, not a query the caller can correct.
    """
    try:
        return int(source_id)
    except ValueError as error:
        msg = "A search projection is keyed by an unparsable build identifier."
        raise DataIntegrityError(msg, context={"source_id": source_id}) from error


async def hydrate_builds(
    build_queries: BuildQueryService,
    hits: Sequence[SearchHit],
) -> dict[int, PublicBuildSummary]:
    """Load current build rows for search hits and log any missing rows.

    Build descriptions and other facts may have changed since indexing. Render
    build results from these rows rather than copying the search projection.
    """
    hit_ids = [build_hit_id(hit.source_id) for hit in hits if hit.resource_kind == "build"]
    if not hit_ids:
        return {}
    summaries = {build.id: build for build in await build_queries.get_public_summaries(hit_ids)}
    missing = [identifier for identifier in hit_ids if identifier not in summaries]
    if missing:
        logger.warning("Search projection referenced missing builds", extra={"build_ids": missing})
    return summaries


router = Router(
    dependencies={
        "build_queries": Provide(get_build_queries, sync_to_thread=False),
        "search_service": Provide(get_search, sync_to_thread=False),
    },
    path="/search",
    tags=["search"],
    route_handlers=[export_search, list_search_fields, suggest_terms, search],
)
