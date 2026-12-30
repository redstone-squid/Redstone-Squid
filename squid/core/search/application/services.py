"""Search orchestration shared by the bot and API."""

import logging
from collections.abc import Mapping
from dataclasses import replace
from typing import Protocol

from squid.core.builds.domain.expansion import DoorParameterization
from squid.core.errors import ErrorCode, ValidationError
from squid.core.observability import add_counter
from squid.core.pagination import MAX_PAGE_OFFSET, PageAnchor
from squid.core.records.application.metrics import RecordHolderSummary
from squid.core.records.application.ports import PublicBuildSummaryReader, RecordCandidateRepository
from squid.core.records.application.read_models import HeldRegion
from squid.core.search.application.embeddings import SearchEmbeddingModel
from squid.core.search.application.fields import FieldRegistry
from squid.core.search.application.parser import SearchQueryParser
from squid.core.search.application.ports import QueryEmbedding, SearchBackend
from squid.core.search.application.query_analysis import is_filter_only
from squid.core.search.application.results import (
    BuildSearchHit,
    MultiSizeSearchHit,
    RecordSearchHit,
    SearchHit,
    SearchPage,
    SpanRange,
)
from squid.core.search.application.spans import SpanQuery
from squid.core.search.domain import QueryClause, SearchMode, SearchQuery, SearchRequest, SearchScope
from squid.core.search.domain.models import SearchRange
from squid.core.search.domain.query import BooleanOperator, QueryExpression, combine_clauses, has_holder_clauses
from squid.core.search.domain.text import normalize_text
from squid.core.unit_of_work import UnitOfWork, UnitOfWorkFactory
from squid.core.validation import (
    AboveMaximum,
    AboveMaximumParams,
    BelowMinimum,
    BelowMinimumParams,
    FieldErrorCode,
    SimpleIssue,
)
from squid_i18n import md_tr

logger = logging.getLogger(__name__)
_SHOWN_RANGES = 3
"""How many ranges of a record over many sizes a result lists."""


class SearchFieldRegistryProvider(Protocol):
    """Load the current public search-field catalog."""

    async def registry(self) -> FieldRegistry: ...


def _apply_ranges(parser: SearchQueryParser, query: SearchQuery, ranges: tuple[SearchRange, ...]) -> SearchQuery:
    if not ranges:
        return query
    expressions = [query.expression] if query.expression is not None else []
    for control in ranges:
        for operator, value in ((">=", control.lower), ("<=", control.upper)):
            if value is not None:
                clause = parser.parse(f"{control.field}{operator}{value}").expression
                assert clause is not None
                expressions.append(clause)
    return parser.query(combine_clauses(BooleanOperator.AND, *expressions))


class SearchService:
    """Search builds, records, and metadata through the shared search index.

    The field registry defines the names and value types accepted in queries and
    sorts. The service resolves both against it, so the backend receives field
    definitions rather than names. The backend filters indexed documents with
    the parsed query and orders the matches. Lexical ranking uses text matches;
    semantic mode adds similarity between model-generated vectors to those
    lexical results.

    Query vectors are generated before opening the search transaction, so a slow
    model call does not hold a database connection. Filter-only queries and explicit
    field sorts do not need a vector.

    Record holders are replaced with current public build summaries, loaded once
    per page, so they match the records API; holders that are not public are dropped.
    """

    def __init__(
        self,
        *,
        uow_factory: UnitOfWorkFactory[SearchUnitOfWork],
        builds: PublicBuildSummaryReader,
        embedding_model: SearchEmbeddingModel | None = None,
    ) -> None:
        self._uow_factory = uow_factory
        self._builds = builds
        self._embedding_model = embedding_model

    async def search(self, request: SearchRequest, *, registry: FieldRegistry | None = None) -> SearchPage:
        """Parse the request, fetch results, and add offset-based page links.

        A caller that just parsed the query can supply the same registry for
        ranges and sorting. An unknown or unsortable sort field raises ValidationError.

        Semantic searches generate their query vector before opening the search
        transaction. An embedding failure is logged and leaves the backend to
        return lexical results with a warning.
        """
        if registry is None and (
            request.parsed_query is None
            or request.sort is not None
            or request.ranges
            or request.include_counts
            or request.distributions
        ):
            registry = await self.fields()
        query: SearchQuery | None = request.parsed_query
        clauses: tuple[QueryClause, ...] = ()
        if query is None:
            assert registry is not None
            parser = SearchQueryParser(registry, scope=request.scope, lenient=request.lenient)
            query = parser.parse(request.query)
            clauses = parser.clauses(query)
        input_query = query
        if request.ranges:
            assert registry is not None
            query = _apply_ranges(SearchQueryParser(registry, scope=request.scope), query, request.ranges)
        sort_field = None
        if request.sort is not None:
            assert registry is not None
            sort_field = registry.resolve(request.sort.field)
            if sort_field is None or not sort_field.supports_sort:
                field_name = request.sort.field
                allowed = sorted(field.name for field in registry.definitions if field.supports_sort)
                raise ValidationError(
                    md_tr(t"search-search-results-sorted = Search results cannot be sorted by {field_name}."),
                    code=ErrorCode.INVALID_QUERY,
                    issues=(SimpleIssue(field="/query/sort", code=FieldErrorCode.UNKNOWN_OPTION),),
                    public_context={"allowed": allowed},
                )
        add_counter("squid.search.requests", attributes={"mode": request.mode.value, "scope": request.scope.value})
        query_embedding = None
        if (
            request.mode is SearchMode.SEMANTIC
            and request.sort is None
            and not is_filter_only(query)
            and self._embedding_model is not None
        ):
            try:
                vector = await self._embedding_model.embed(request.query)
                if vector is not None:
                    query_embedding = QueryEmbedding(vector, self._embedding_model.model_name)
            except Exception:
                logger.exception("Search query embedding generation failed")
        counts = None
        formulas: Mapping[int, DoorParameterization] = {}
        bins: dict[str, list[tuple[int, int, int]]] | None = None
        async with self._uow_factory() as uow:
            backend = uow.search
            result = await backend.search(request, query, sort_field=sort_field, query_embedding=query_embedding)
            growing = {
                build_id
                for hit in result.hits
                if isinstance(hit, MultiSizeSearchHit) and hit.opening is None
                for found in hit.ranges
                for build_id in found.region.holder_ids
            }
            if growing:
                formulas = await uow.record_candidates.door_formulas(growing)
            if request.distributions:
                assert registry is not None
                parser = SearchQueryParser(registry, scope=request.scope)
                bins = {}
                for field in request.distributions:
                    ranges = tuple(control for control in request.ranges if control.field != field)
                    filtered = _apply_ranges(parser, input_query, ranges)
                    bins[field] = await backend.histogram(request, filtered, field)
            if request.include_counts:
                assert registry is not None
                total = None if result.total_is_bounded else result.total
                counts = await self._counts(backend, registry, request, query, total)
        offset = request.offset if result.offset is None else result.offset
        following = offset + request.page_size
        return SearchPage(
            hits=await self._with_holders(result.hits, query, formulas),
            total=result.total,
            total_is_bounded=result.total_is_bounded,
            records_indexing=result.records_indexing,
            next=PageAnchor(offset=following) if following <= MAX_PAGE_OFFSET and following < result.total else None,
            prev=PageAnchor(offset=max(offset - request.page_size, 0)) if offset else None,
            warnings=result.warnings,
            offset=offset,
            clauses=clauses,
            query=input_query,
            counts=counts,
            distributions=bins,
        )

    async def _with_holders(
        self, hits: tuple[SearchHit, ...], query: SearchQuery, formulas: Mapping[int, DoorParameterization]
    ) -> tuple[SearchHit, ...]:
        """Name the public holders, and measure ranges of sizes with the `formulas` of doors that expand."""
        records = [
            record
            for hit in hits
            for record in (hit.records if isinstance(hit, BuildSearchHit) else (hit,))
            if isinstance(record, RecordSearchHit)
        ]
        ranges = [found for hit in hits if isinstance(hit, MultiSizeSearchHit) for found in hit.ranges]
        holder_ids = tuple(
            dict.fromkeys(
                (
                    *(id for record in records for id in record.holder_build_ids),
                    *(id for found in ranges for id in found.region.holder_ids),
                )
            )
        )
        if not holder_ids:
            return hits
        builds = {
            build.id: build for build in await self._builds.get_public_summaries(holder_ids, include_holding=False)
        }

        def summarize(record: RecordSearchHit) -> RecordSearchHit:
            holders = tuple(
                RecordHolderSummary.from_build(builds[id]) for id in record.holder_build_ids if id in builds
            )
            build = builds.get(record.build_id)
            return replace(
                record, holders=holders, build_title=build.catalogue_name.inline if build else record.build_title
            )

        spans = SpanQuery.from_query(query)
        creators = spans.creators if spans is not None else frozenset[str]()

        def credits_creator(found: SpanRange) -> bool:
            credited = (creator for holder in found.holders for creator in holder.creators)
            return any(
                normalize_text(name) in creators
                for creator in credited
                for name in (creator.name, str(creator.account_id))
            )

        def fill_ranges(hit: MultiSizeSearchHit) -> MultiSizeSearchHit:
            named = [
                replace(
                    found,
                    holders=tuple(
                        RecordHolderSummary.from_build(builds[id]) for id in found.region.holder_ids if id in builds
                    ),
                )
                for found in hit.ranges
            ]
            # Show what the named creator wins, unless the name only matched some other way.
            named = [found for found in named if credits_creator(found)] or named
            shown = named[:_SHOWN_RANGES]
            if hit.opening is None:
                shown = [
                    replace(found, volume=HeldRegion.measure(found.region, builds, formulas).volume) for found in shown
                ]
            return replace(hit, ranges=tuple(shown), remaining_ranges=len(named) - len(shown))

        return tuple(
            replace(hit, records=tuple(summarize(record) for record in hit.records))
            if isinstance(hit, BuildSearchHit)
            else summarize(hit)
            if isinstance(hit, RecordSearchHit)
            else fill_ranges(hit)
            if isinstance(hit, MultiSizeSearchHit)
            else hit
            for hit in hits
        )

    @staticmethod
    async def _counts(
        backend: SearchBackend,
        registry: FieldRegistry,
        request: SearchRequest,
        current: SearchQuery,
        total: int | None,
    ) -> dict[SearchScope, int | None]:
        """Count ungrouped matches without the ranking limit, skipping incompatible scopes.

        The current scope reuses an exact `total`; None leaves its count unknown.
        """
        counts: dict[SearchScope, int | None] = dict.fromkeys(SearchScope)
        # Most queries read the same in every scope, so one scan can count them together.
        # Holder filters apply to records but not to a query parsed for builds.
        shared: dict[tuple[QueryExpression | None, bool], tuple[SearchQuery, list[SearchScope]]] = {}
        for scope in SearchScope:
            query = current
            if scope is request.scope:
                # Ranked pages can omit candidates and grouping can merge documents.
                one_per_document = not request.group_by_build or scope is SearchScope.BUILDS
                if (
                    one_per_document
                    and request.variants_of is None
                    and (request.sort is not None or is_filter_only(current))
                ):
                    counts[scope] = total
                    continue
            else:
                try:
                    parser = SearchQueryParser(registry, scope=scope, lenient=request.lenient)
                    query = _apply_ranges(parser, parser.parse(request.query), request.ranges)
                except ValidationError:
                    continue
            key = query.expression, has_holder_clauses(query)
            shared.setdefault(key, (query, []))[1].append(scope)
        unscoped = replace(request, parsed_query=None, related_record_limit=None)
        for query, scopes in shared.values():
            counts |= await backend.counts(unscoped, query, scopes)
        return counts

    async def suggest(self, query: str | SearchQuery, *, limit: int = 5) -> tuple[str, ...]:
        """Suggest indexed titles; limit must be between 1 and 25."""
        if not 1 <= limit <= 25:
            msg = "suggestion limit must be between 1 and 25"
            raise ValidationError(
                msg,
                issues=(
                    BelowMinimum(field="limit", params=BelowMinimumParams(minimum=1))
                    if limit < 1
                    else AboveMaximum(field="limit", params=AboveMaximumParams(maximum=25)),
                ),
            )
        async with self._uow_factory() as uow:
            parsed = (
                SearchQueryParser(await uow.search_fields.registry()).parse(query) if isinstance(query, str) else query
            )
            return await uow.search.suggest(parsed, limit=limit)

    async def fields(self) -> FieldRegistry:
        """Return the field registry used by query parsing."""
        async with self._uow_factory() as uow:
            return await uow.search_fields.registry()


class SearchUnitOfWork(UnitOfWork, Protocol):
    """Read search documents and the field catalog in one transaction."""

    @property
    def search(self) -> SearchBackend: ...

    @property
    def search_fields(self) -> SearchFieldRegistryProvider: ...

    @property
    def record_candidates(self) -> RecordCandidateRepository: ...
