"""PostgreSQL search backend."""

import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from itertools import batched
from typing import override

from sqlalchemy import BigInteger, Select, case, func, or_, select, true
from sqlalchemy.ext.asyncio import AsyncSession, AsyncSessionTransaction
from sqlalchemy.orm import aliased
from sqlalchemy.sql.elements import ColumnElement

from squid.core.catalogue.domain.titles import FormattedTitle
from squid.core.errors import ValidationError
from squid.core.records.infrastructure.reads import RecordCategory
from squid.core.search.application import (
    RankedCandidate,
    RankingBranch,
    SearchBackend,
    SearchSlice,
    is_filter_only,
    positive_text_expressions,
)
from squid.core.search.application.parser import SearchQueryParser
from squid.core.search.application.ports import QueryEmbedding
from squid.core.search.application.query_analysis import close_match_terms, mentions_field
from squid.core.search.application.ranking import Relevance
from squid.core.search.application.results import RecordSearchHit
from squid.core.search.domain import (
    FieldDefinition,
    SearchMode,
    SearchQuery,
    SearchRequest,
    SearchScope,
    TextExpression,
)
from squid.core.search.domain.query import expression_applies_to
from squid.core.search.domain.text import TermExpansion, clues, terms
from squid.core.search.infrastructure.compiler import clue_lookup, compile_holder_query, compile_query, rank_query
from squid.core.search.infrastructure.coverage import missing_current_records, pending_record_requests
from squid.core.search.infrastructure.fields import PostgresFieldRegistryProvider
from squid.core.search.infrastructure.results import ResultOrder, ResultPager
from squid.core.search.infrastructure.vocabulary import expand_words, title_matches
from squid.core.search.models import SearchDocument, SearchValue

_CANDIDATE_LIMIT = 200
_PUBLIC_BUILD_STATUSES = frozenset({"approved"})
_SEMANTIC_WARNING = "Semantic search is temporarily unavailable; showing lexical results."
logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class _Candidate:
    id: int
    kind: str
    heading: bool = False
    similarity: float = 0.0


class PostgresSearchBackend(SearchBackend):
    """Filter search documents and choose the order in which ResultPager pages them.

    Unquoted words also match indexed close spellings, looked up once per search.
    An explicit field sort orders all matches by that field. With no sort and no
    positive text to rank, matches use title order. Otherwise, full-text rank
    selects candidates with exact headings first. Record searches add records
    whose heading contains every word. Semantic mode adds a vector-similarity
    list. Score the combined pool from the same field values and occurrences
    used to explain the page.

    Every branch applies the complete query and visibility filters. Ranked totals
    count the combined candidate pool, while sorted and filter-only totals count
    everything that matches.
    """

    def __init__(self, active_session: Callable[[], AsyncSession]) -> None:
        self._active_session = active_session
        self._last_expansion: tuple[AsyncSessionTransaction, frozenset[str], frozenset[str], TermExpansion] | None = (
            None
        )

    @override
    async def search(
        self,
        request: SearchRequest,
        query: SearchQuery,
        *,
        sort_field: FieldDefinition | None = None,
        query_embedding: QueryEmbedding | None = None,
    ) -> SearchSlice:
        """Search indexed documents and return the window starting at `request.offset`."""
        session = self._active_session()
        expansion = await self._expansion(session, query)
        predicate = self.compile_predicate(request, query, expansion)
        order: ResultOrder = sort_field
        warnings: tuple[str, ...] = ()
        bounded = False
        pager = ResultPager(session, request, query, expansion)
        if sort_field is None and not is_filter_only(query):
            order, warnings, bounded = await self._ranked(session, request, query, predicate, query_embedding, pager)
        page = await pager.page(predicate, order, warnings=warnings)
        indexing = False
        if (
            request.include_record_index_health
            and request.scope is SearchScope.RECORDS
            and len(page.hits) < request.page_size
        ):
            indexing = bool(
                await session.scalar(select(pending_record_requests.exists() | missing_current_records.exists()))
            )
        return replace(page, total_is_bounded=bounded, records_indexing=indexing)

    @override
    async def build_records(
        self, build_key: str, request: SearchRequest, query: SearchQuery
    ) -> tuple[RecordSearchHit, ...]:
        if request.scope is not SearchScope.BUILDS or not request.group_by_build:
            msg = "Only grouped build searches have a related record preview."
            raise ValueError(msg)
        session = self._active_session()
        title = await session.scalar(
            select(SearchDocument.title).where(
                SearchDocument.resource_kind == "build",
                SearchDocument.source_key == build_key,
                _visible_builds(
                    request.visible_statuses if request.visible_statuses is not None else _PUBLIC_BUILD_STATUSES
                ),
            )
        )
        if title is None:
            return ()
        expansion = await self._expansion(session, query)
        pager = ResultPager(session, replace(request, related_record_limit=None), query, expansion)
        records, _ = await pager.related_records({build_key: title}, {})
        return records.get(build_key, ())

    async def matching_searches(self, build_id: int, searches: Sequence[str]) -> list[str]:
        """Match one newly approved document against distinct saved build queries."""
        session = self._active_session()
        registry = await PostgresFieldRegistryProvider(self._active_session).registry()
        parser = SearchQueryParser(registry, scope=SearchScope.BUILDS, group_text=False)
        matched: list[str] = []
        # Bound the statement size while sharing one document lookup across filters.
        for batch in batched(searches, 24, strict=False):
            parsed: dict[str, tuple[SearchQuery, frozenset[str]]] = {}
            for text in batch:
                try:
                    query = parser.parse(text)
                except ValidationError:
                    # A retired field must not block other readers' deliveries.
                    continue
                parsed[text] = query, close_match_terms(query)
            expansion = await expand_words(session, {word for _, words in parsed.values() for word in words})
            predicates: dict[str, ColumnElement[bool]] = {}
            for text, (query, words) in parsed.items():
                request = SearchRequest(text, scope=SearchScope.BUILDS)
                local = TermExpansion({word: expansion.close[word] for word in words if word in expansion.close})
                predicates[text] = self.compile_predicate(request, query, local)
            if predicates:
                statement = select(*predicates.values()).where(
                    SearchDocument.resource_kind == "build", SearchDocument.source_key == str(build_id)
                )
                row = (await session.execute(statement)).one_or_none()
                if row is not None:
                    matched.extend(text for text, found in zip(predicates, row, strict=True) if found)
        return matched

    async def matching_keys(self, request: SearchRequest) -> Select[str]:
        """Select every matching document for a catalogue-ordered listing."""
        registry = await PostgresFieldRegistryProvider(self._active_session).registry()
        query = SearchQueryParser(registry, scope=request.scope, lenient=request.lenient).parse(request.query)
        expansion = await self._expansion(self._active_session(), query)
        predicate = self.compile_predicate(request, query, expansion)
        keys = select(SearchDocument.source_key).where(predicate)
        if request.scope is SearchScope.RECORDS:
            keys = keys.where(SearchDocument.status == "current")
        return keys

    @override
    async def histogram(self, request: SearchRequest, query: SearchQuery, field: str) -> list[tuple[int, int, int]]:
        session = self._active_session()
        expansion = await self._expansion(session, query)
        measurement = aliased(SearchValue)
        value = measurement.numeric_value
        values = (
            select(
                SearchDocument.id,
                value.label("value"),
                func.min(value).over().label("low"),
                func.max(value).over().label("high"),
            )
            .join(measurement, measurement.document_id == SearchDocument.id)
            .where(
                self.compile_predicate(request, query, expansion),
                measurement.field_name == field,
                value.is_not(None),
                or_(
                    measurement.holder_build_id.is_(None),
                    compile_holder_query(query, measurement.holder_build_id, expansion),
                ),
            )
            .subquery()
        )
        # Integral units keep even a constant-valued distribution one unit wide.
        step = func.ceil((values.c.high - values.c.low + 1) / 20)
        lower = values.c.low + func.floor((values.c.value - values.c.low) / step) * step
        stmt = select(lower, lower + step, func.count(values.c.id.distinct())).group_by(lower, step).order_by(lower)
        return [(int(lo), int(hi), count) for lo, hi, count in await session.execute(stmt)]

    @override
    async def count(self, request: SearchRequest, query: SearchQuery) -> int:
        session = self._active_session()
        predicate = self.compile_predicate(request, query, await self._expansion(session, query))
        return await session.scalar(select(func.count(SearchDocument.id)).where(predicate)) or 0

    def compile_predicate(
        self, request: SearchRequest, query: SearchQuery, expansion: TermExpansion | None = None
    ) -> ColumnElement[bool]:
        """Compile scope, visibility policy, and the complete user predicate.

        Retired records only match a query that mentions `record_state`.
        """
        return visible_documents(
            request.scope,
            statuses=request.visible_statuses,
            include_retired=mentions_field(query, "record_state"),
        ) & compile_query(query, expansion or TermExpansion())

    @override
    async def suggest(self, query: SearchQuery, *, limit: int) -> tuple[str, ...]:
        """Suggest titles in any indexed language."""
        text = _ranking_text(query)
        if not text:
            return ()
        session = self._active_session()
        titles = await title_matches(session, text)
        # Many builds share a category. The text endpoint needs one suggestion
        # per title even when the first page of builds all have the same name.
        score = func.max(titles.c.score).label("score")
        distinct_titles = (
            select(func.min(SearchDocument.id).label("id"), score)
            .join(titles, titles.c.document_id == SearchDocument.id)
            .where(_visible_builds(_PUBLIC_BUILD_STATUSES))
            .group_by(SearchDocument.title)
            .order_by(score.desc(), SearchDocument.title)
            .limit(limit)
            .subquery()
        )
        statement = (
            select(SearchDocument.title, SearchDocument.document_data["title_parts"].label("parts"))
            .join(distinct_titles, distinct_titles.c.id == SearchDocument.id)
            .order_by(distinct_titles.c.score.desc(), SearchDocument.title)
        )
        rows = await session.execute(statement)
        labels = (FormattedTitle.from_parts(row.parts).render().inline if row.parts else row.title for row in rows)
        return tuple(dict.fromkeys(labels))

    async def _expansion(self, session: AsyncSession, query: SearchQuery) -> TermExpansion:
        """Share vocabulary lookups across a page, its histograms and its scope counts."""
        texts = frozenset(
            e.value for e in positive_text_expressions(query) if isinstance(e, TextExpression) and not e.phrase
        )
        words = close_match_terms(query)
        if not words:
            return TermExpansion()
        transaction = session.get_transaction()
        cached = self._last_expansion
        if cached is not None and cached[0] is transaction and cached[1] == words and cached[2] == texts:
            return cached[3]
        expansion = await expand_words(session, words, texts)
        if (transaction := session.get_transaction()) is not None:
            self._last_expansion = (transaction, words, texts, expansion)
        return expansion

    async def _ranked(
        self,
        session: AsyncSession,
        request: SearchRequest,
        query: SearchQuery,
        predicate: ColumnElement[bool],
        query_embedding: QueryEmbedding | None,
        pager: ResultPager,
    ) -> tuple[dict[int, RankedCandidate], tuple[str, ...], bool]:
        """Collect candidates and score the evidence for each distinct document.

        Each branch contributes at most `_CANDIDATE_LIMIT` documents. Only these
        candidates are paged, so pagination ends at the documents we actually
        ranked even when more match the filters.
        """
        text = _ranking_text(query)
        # Record shorthand parses the leading base title as a filter. Keep it in
        # the heading comparison so "fastest 2x2 door" favors the general record.
        record_query = request.scope is SearchScope.RECORDS or (
            request.scope is SearchScope.ALL
            and query.expression is not None
            and expression_applies_to(query.expression, SearchScope.RECORDS)
            and not expression_applies_to(query.expression, SearchScope.BUILDS)
        )
        heading_terms = sorted(set(terms(request.query if record_query else text)))
        branches: dict[RankingBranch, Sequence[_Candidate]] = {}
        lookups = {word: clue_lookup(word, pager.expansion) for word in dict.fromkeys(clues(text))}
        if (ranking := rank_query(text)) is not None:
            # Give complete matches a chance to enter the pool even when the
            # rarest word only matched through spelling correction.
            vector = SearchDocument.search_vector
            score = func.ts_rank(vector, ranking, 32)
            if pager.expansion.close:
                # A typo-only hit still competes on which fields it matched.
                expanded = rank_query(text, pager.expansion)
                score = case((vector.bool_op("@@")(ranking), 1.0 + score), else_=func.ts_rank(vector, expanded, 32))
            if 1 < len(lookups) <= 16:
                for hit in lookups.values():
                    score = score + case((hit, 2.0), else_=0.0)
            branches[RankingBranch.FULL_TEXT] = await self._candidate_rows(session, predicate, score, heading_terms)
        if record_query and heading_terms:
            # A holder can match the same words as a category. Prefer records whose own
            # heading has every word, and among those the most general category.
            heading_rank = -func.cardinality(SearchDocument.heading_terms)
            if request.scope is SearchScope.RECORDS and not request.group_by_build:
                # Select candidates in browse order before the branch limit cuts off equally relevant headings.
                category_id = SearchDocument.document_data["category_id"].astext.cast(BigInteger)
                category = (
                    select(RecordCategory.catalogue_order).where(RecordCategory.id == category_id).scalar_subquery()
                )
                heading_rank = -func.dense_rank().over(
                    order_by=(category, func.cardinality(SearchDocument.heading_terms))
                )
            branches[RankingBranch.RECORD_TITLE] = await self._candidate_rows(
                session,
                predicate
                & (SearchDocument.resource_kind == "record")
                & SearchDocument.heading_terms.contains(heading_terms),
                heading_rank,
                heading_terms,
            )
        warnings: tuple[str, ...] = ()
        if request.mode is SearchMode.SEMANTIC:
            if query_embedding is None:
                warnings = (_SEMANTIC_WARNING,)
            else:
                try:
                    # A failed vector query must leave lexical results usable.
                    async with session.begin_nested():
                        branches[RankingBranch.SEMANTIC] = await self._semantic_candidates(
                            session, predicate, query_embedding
                        )
                except Exception:
                    logger.exception("Semantic search candidate lookup failed")
                    warnings = (_SEMANTIC_WARNING,)
        sources: dict[int, list[RankingBranch]] = {}
        semantic: dict[int, float] = {}
        kinds: dict[int, str] = {}
        for branch, candidates in branches.items():
            for candidate in candidates:
                kinds[candidate.id] = candidate.kind
                found = sources.setdefault(candidate.id, [])
                if candidate.heading and RankingBranch.EXACT not in found:
                    found.append(RankingBranch.EXACT)
                found.append(branch)
                if branch is RankingBranch.SEMANTIC:
                    semantic[candidate.id] = candidate.similarity
        if not sources:
            return {}, warnings, False
        evidence = await pager.explain_candidates(kinds)
        relevance = await self._relevance(session, request, lookups)
        ranked = {}
        for key, found in sources.items():
            score = relevance.score(evidence[key], semantic=semantic.get(key, 0.0))
            if RankingBranch.EXACT in found:
                score *= 1.25
            if RankingBranch.RECORD_TITLE in found:
                score *= 1.12
            ranked[key] = RankedCandidate(key, score, tuple(found))
        return ranked, warnings, any(len(branch) == _CANDIDATE_LIMIT for branch in branches.values())

    @staticmethod
    async def _relevance(
        session: AsyncSession, request: SearchRequest, lookups: dict[str, ColumnElement[bool]]
    ) -> Relevance:
        """Measure document frequency before applying this query's filters or candidate budget."""
        if len(lookups) <= 1 or len(lookups) > 16:
            return Relevance(dict.fromkeys(lookups, 1.0))
        visible = visible_documents(request.scope, statuses=request.visible_statuses)
        corpus = select(func.count()).select_from(SearchDocument).where(visible)
        counts = select(corpus.scalar_subquery(), *(corpus.where(hit).scalar_subquery() for hit in lookups.values()))
        total, *frequencies = (await session.execute(counts)).one()
        return Relevance.from_counts(total, dict(zip(lookups, frequencies, strict=True)))

    async def _candidate_rows(
        self,
        session: AsyncSession,
        predicate: ColumnElement[bool],
        score: ColumnElement[float] | ColumnElement[int],
        heading_terms: list[str],
    ) -> tuple[_Candidate, ...]:
        exact = SearchDocument.heading_terms == heading_terms
        statement = (
            select(SearchDocument.id, SearchDocument.resource_kind, exact)
            .where(predicate)
            .order_by(exact.desc(), score.desc(), SearchDocument.resource_kind, SearchDocument.source_key)
            .limit(_CANDIDATE_LIMIT)
        )
        return tuple(_Candidate(key, kind, heading=heading) for key, kind, heading in await session.execute(statement))

    async def _semantic_candidates(
        self,
        session: AsyncSession,
        predicate: ColumnElement[bool],
        embedding: QueryEmbedding,
    ) -> tuple[_Candidate, ...]:
        distance = SearchDocument.embedding.cosine_distance(embedding.vector)
        # Choose the nearest documents across the index first, then apply filters.
        # A restrictive filter can therefore leave fewer than the candidate limit.
        nearest = (
            select(SearchDocument.id, distance.label("distance"))
            .where(SearchDocument.embedding.is_not(None), SearchDocument.embedding_model == embedding.model)
            .order_by(distance)
            .limit(_CANDIDATE_LIMIT)
            .subquery()
        )
        statement = (
            select(SearchDocument.id, SearchDocument.resource_kind, nearest.c.distance)
            .join(nearest, SearchDocument.id == nearest.c.id)
            .where(predicate)
            .order_by(nearest.c.distance)
        )
        return tuple(
            _Candidate(key, kind, similarity=1 - float(distance))
            for key, kind, distance in await session.execute(statement)
        )


def visible_documents(
    scope: SearchScope, *, statuses: frozenset[str] | None = None, include_retired: bool = False
) -> ColumnElement[bool]:
    """Restrict results and indexed completions to the same catalogue."""
    kind = SearchDocument.resource_kind
    if scope is SearchScope.METADATA:
        return kind.not_in(("record", "build"))
    predicate: ColumnElement[bool] = true()
    if scope is SearchScope.RECORDS:
        predicate = kind == "record"
    elif scope is SearchScope.BUILDS:
        predicate = kind == "build"
    if scope is not SearchScope.RECORDS:
        predicate &= _visible_builds(_PUBLIC_BUILD_STATUSES if statuses is None else statuses)
    if scope is not SearchScope.BUILDS and not include_retired:
        predicate &= or_(kind != "record", SearchDocument.status == "current")
    return predicate


def _visible_builds(statuses: frozenset[str]) -> ColumnElement[bool]:
    """Restrict build statuses while leaving records and metadata eligible."""
    return or_(
        SearchDocument.resource_kind != "build",
        func.lower(SearchDocument.status).in_(sorted(status.casefold() for status in statuses)),
    )


def _ranking_text(query: SearchQuery) -> str:
    values: list[str] = []
    for expression in positive_text_expressions(query):
        if isinstance(expression, TextExpression):
            values.append(expression.value)
        elif not isinstance(expression.value, bool | int | float):
            values.append(str(expression.value))
    return " ".join(values)
