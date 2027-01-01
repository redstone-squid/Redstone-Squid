"""PostgreSQL search backend."""

import logging
from collections.abc import Callable, Collection, Hashable, Sequence
from dataclasses import dataclass, field, replace
from itertools import batched, islice
from typing import Any, override

from sqlalchemy import BigInteger, Double, Select, and_, any_, case, func, literal, or_, select
from sqlalchemy import cast as sql_cast
from sqlalchemy import text as sql_text
from sqlalchemy.ext.asyncio import AsyncSession, AsyncSessionTransaction
from sqlalchemy.orm import aliased
from sqlalchemy.sql.elements import ColumnElement

from squid.core.builds.domain.openings import Opening
from squid.core.catalogue.domain.titles import FormattedTitle
from squid.core.errors import ValidationError
from squid.core.records.application.read_models import VolumeRange
from squid.core.records.domain.regions.spans import SpanShape
from squid.core.records.infrastructure.doors.multi_size_records import PostgresMultiSizeRecords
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
from squid.core.search.application.results import (
    MultiSizeSearchHit,
    RecordSearchHit,
    RecordVariant,
    SearchHit,
    SpanRange,
)
from squid.core.search.application.spans import SpanQuery
from squid.core.search.domain import (
    FieldDefinition,
    SearchMode,
    SearchQuery,
    SearchRequest,
    SearchScope,
    TextExpression,
)
from squid.core.search.domain.query import expression_applies_to
from squid.core.search.domain.text import TermExpansion, clues, normalize_text, terms
from squid.core.search.infrastructure.compiler import clue_lookup, compile_holder_query, compile_query, rank_query
from squid.core.search.infrastructure.coverage import missing_current_records, pending_record_requests
from squid.core.search.infrastructure.families import FamilyMember, count_families, family_members, in_family_of
from squid.core.search.infrastructure.fields import PostgresFieldRegistryProvider
from squid.core.search.infrastructure.hits import document_hit
from squid.core.search.infrastructure.results import HIT_COLUMNS, ResultOrder, ResultPager
from squid.core.search.infrastructure.vocabulary import common_word_counts, expand_words, title_matches
from squid.core.search.models import SearchDocument, SearchDocumentContent, SearchValue

_CANDIDATE_LIMIT = 200
_FAMILY_POOL = 2_000
"""How many documents to read to find `_CANDIDATE_LIMIT` results whose record variants are collapsed."""
_SHOWN_VARIANTS = 3
_KIND_SCOPES = {"record": SearchScope.RECORDS, "span": SearchScope.RECORDS, "build": SearchScope.BUILDS}
_PUBLIC_BUILD_STATUSES = frozenset({"approved"})
_SEMANTIC_WARNING = "Semantic search is temporarily unavailable; showing lexical results."
_BUILD_ID_SCORE = 1_000.0
"""Added for the build whose ID was searched. Above any score its text can earn."""
logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class _Candidate:
    id: int
    kind: str
    heading: bool = False
    similarity: float = 0.0
    matched: int = 0
    """Grows with the words of the query it matches."""


@dataclass(slots=True)
class _Families:
    """The record variants that one result stands for, by document ID."""

    members: dict[int, FamilyMember] = field(default_factory=dict)
    variants: dict[int, list[int]] = field(default_factory=dict)
    """Each lead's other matches, plainest first."""

    def collapse(
        self, branches: dict[RankingBranch, Sequence[_Candidate]]
    ) -> dict[RankingBranch, Sequence[_Candidate]]:
        """Leave each family only its lead: the plainest of the records that match the most words.

        A branch that found any of a family counts as finding its lead.
        """
        families: dict[Hashable, dict[int, _Candidate]] = {}
        for candidate in (each for found in branches.values() for each in found):
            known = families.setdefault(self._family(candidate), {}).get(candidate.id)
            if known is None or known.matched < candidate.matched:
                families[self._family(candidate)][candidate.id] = candidate
        leads: dict[Hashable, _Candidate] = {}
        for family, found in families.items():
            lead, *others = sorted(found.values(), key=self._plainness)
            leads[family] = lead
            if others:
                self.variants[lead.id] = [other.id for other in others]
        return {
            branch: tuple(
                replace(leads[family], similarity=similarity)
                for family, similarity in islice(self._first(found).items(), _CANDIDATE_LIMIT)
            )
            for branch, found in branches.items()
        }

    def _family(self, candidate: _Candidate) -> Hashable:
        member = self.members.get(candidate.id)
        return candidate.id if member is None else (candidate.kind, member.family)

    def _first(self, candidates: Sequence[_Candidate]) -> dict[Hashable, float]:
        """Each family in the order a branch found it, with its best similarity."""
        found: dict[Hashable, float] = {}
        for candidate in candidates:
            found.setdefault(self._family(candidate), candidate.similarity)
        return found

    def _plainness(self, candidate: _Candidate) -> tuple[bool, int, bool, int, int]:
        member = self.members.get(candidate.id)
        if member is None:
            return not candidate.heading, -candidate.matched, False, 0, candidate.id
        return not candidate.heading, -candidate.matched, not member.all_time, member.restrictions, candidate.id


class PostgresSearchBackend(SearchBackend):
    """Filter search documents and choose the order in which ResultPager pages them.

    Unquoted words also match indexed close spellings, looked up once per search.
    A query that is only a number also matches the build with that ID and ranks it first.
    An explicit field sort orders all matches by that field. With no sort and no
    positive text to rank, matches use title order. Otherwise, full-text rank
    selects candidates with exact headings first. Record searches add records
    whose heading contains every word. Semantic mode adds a vector-similarity
    list. Score the combined pool from the same field values and occurrences
    used to explain the page.

    Every branch applies the complete query and visibility filters. Ranked totals
    count the combined candidate pool, while sorted and filter-only totals count
    matches up to a bound.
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
        session = await self._session()
        expansion = await self._expansion(session, query)
        spans = SpanQuery.from_query(query)
        predicate = await self._with_spans(session, request, query, expansion)
        if request.variants_of is not None:
            predicate &= await in_family_of(session, request.variants_of)
        families = _Families()
        order: ResultOrder = sort_field
        warnings: tuple[str, ...] = ()
        bounded = False
        pager = ResultPager(session, request, query, expansion)
        if sort_field is None and not is_filter_only(query):
            order, warnings, bounded = await self._ranked(
                session, request, query, predicate, query_embedding, pager, families
            )
        page = await pager.page(predicate, order, warnings=warnings)
        hits = await self._fill_spans(page.hits, spans)
        if families.variants:
            hits = await self._with_variants(session, hits, families, pager)
        page = replace(page, hits=hits)
        indexing = False
        if (
            request.include_record_index_health
            and request.scope is SearchScope.RECORDS
            and len(page.hits) < request.page_size
        ):
            indexing = bool(
                await session.scalar(select(pending_record_requests.exists() | missing_current_records.exists()))
            )
        return replace(page, total_is_bounded=bounded or page.total_is_bounded, records_indexing=indexing)

    async def matching_searches(self, build_id: int, searches: Sequence[str]) -> list[str]:
        """Match one newly approved document against distinct saved build queries."""
        session = await self._session()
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
        expansion = await self._expansion(await self._session(), query)
        predicate = self.compile_predicate(request, query, expansion)
        keys = select(SearchDocument.source_key).where(predicate)
        if request.scope is SearchScope.RECORDS:
            keys = keys.where(SearchDocument.status == "current")
        return keys

    async def matching_titles(self, request: SearchRequest, releases: frozenset[int] | None) -> Select[int]:
        """Select the record titles that match at one of `releases`, or at all-time when it is None."""
        scopes = (
            [normalize_text("all_time")] if releases is None else [str(version_id) for version_id in sorted(releases)]
        )
        documents = (await self.matching_keys(request)).where(
            select(SearchValue.document_id)
            .where(
                SearchValue.document_id == SearchDocument.id,
                SearchValue.field_name == "record_version",
                SearchValue.normalized_text.in_(scopes),
            )
            .correlate(SearchDocument)
            .exists()
        )
        # Keys are `record:<title ID>` with an optional `@<version ID>`.
        record_id: ColumnElement[int] = sql_cast(func.substring(SearchDocument.source_key, "[0-9]+"), BigInteger)
        return documents.with_only_columns(record_id)

    async def match_score(self, request: SearchRequest) -> ColumnElement[float] | None:
        """Score how well a document matches, for ordering what `matching_keys` selects.

        Exact headings score highest, then documents matching more of the words. Returns None
        when the query only filters, which leaves nothing to rank.
        """
        registry = await PostgresFieldRegistryProvider(self._active_session).registry()
        query = SearchQueryParser(registry, scope=request.scope, lenient=request.lenient).parse(request.query)
        text = _ranking_text(query)
        expansion = await self._expansion(await self._session(), query)
        score = _full_text_score(text, _clue_lookups(text, expansion), expansion)
        if score is None:
            return None
        exact = SearchDocument.heading_terms == sorted(set(terms(text)))
        # Above any sum of word matches, since a query longer than 16 words adds none.
        score = score + case((exact, 100.0), else_=0.0)
        if query.build_id is not None:
            score = score + case((_has_build_id(query.build_id), _BUILD_ID_SCORE), else_=0.0)
        return sql_cast(score, Double)

    @override
    async def histogram(self, request: SearchRequest, query: SearchQuery, field: str) -> list[tuple[int, int, int]]:
        session = await self._session()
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
    async def counts(
        self, request: SearchRequest, query: SearchQuery, scopes: Collection[SearchScope]
    ) -> dict[SearchScope, int]:
        session = await self._session()
        scope = next(iter(scopes)) if len(scopes) == 1 else SearchScope.ALL
        expansion = await self._expansion(session, query)
        predicate = await self._with_spans(session, replace(request, scope=scope), query, expansion)
        kind = SearchDocument.resource_kind
        counts = dict.fromkeys(SearchScope, 0)
        for found, count in await session.execute(select(kind, func.count()).where(predicate).group_by(kind)):
            counts[SearchScope.ALL] += count
            counts[_KIND_SCOPES.get(found, SearchScope.METADATA)] += count
        if request.collapse_variants and request.sort is None and not is_filter_only(query):
            records = await count_families(session, predicate)
            counts[SearchScope.ALL] += records - counts[SearchScope.RECORDS]
            counts[SearchScope.RECORDS] = records
        return {scope: counts[scope] for scope in scopes}

    def compile_predicate(
        self, request: SearchRequest, query: SearchQuery, expansion: TermExpansion | None = None
    ) -> ColumnElement[bool]:
        """Compile scope, visibility policy, and the complete user predicate.

        Retired records only match a query that mentions `record_state`. Records that cover many
        sizes never match; `_with_spans` adds them.
        """
        matched = compile_query(query, expansion or TermExpansion())
        if query.build_id is not None:
            matched = or_(matched, _has_build_id(query.build_id))
        return (
            visible_documents(
                request.scope,
                statuses=request.visible_statuses,
                include_retired=mentions_field(query, "record_state"),
            )
            & matched
        )

    async def _with_spans(
        self, session: AsyncSession, request: SearchRequest, query: SearchQuery, expansion: TermExpansion
    ) -> ColumnElement[bool]:
        """Compile a predicate that also matches the records over many sizes that answer the query.

        They are looked up first, by document ID, because their sizes and volumes follow other
        rules than a document's own fields. Searches that match none keep their plain predicate.
        """
        predicate = self.compile_predicate(request, query, expansion)
        spans = SpanQuery.from_query(query)
        if spans is None or request.scope not in (SearchScope.ALL, SearchScope.RECORDS):
            return predicate
        # Read the few span documents before testing them. PostgreSQL misjudges the other conditions
        # and would start from every document that meets one of them.
        kind = aliased(SearchDocument)
        candidates = func.array(select(kind.id).where(kind.resource_kind == "span").scalar_subquery())
        statement = (
            select(SearchDocument.id, SearchDocument.source_key)
            .join(SearchDocument.content)
            .where(SearchDocument.id == any_(candidates), compile_query(spans.query, expansion))
            .order_by(SearchDocument.normalized_title, SearchDocument.id)
            .limit(_FAMILY_POOL if request.collapse_variants else _CANDIDATE_LIMIT)
        )
        if spans.opening is not None:
            statement = statement.where(_span_includes(spans.opening))
        documents = {int(key): id_ for id_, key in await session.execute(statement)}
        if spans.volumes and spans.opening is not None and documents:
            store = PostgresMultiSizeRecords(self._active_session)
            winners = await store.winners_at((await store.get_many(documents)).values(), spans.opening)
            documents = {
                key: id_
                for key, id_ in documents.items()
                if (winner := winners.get(key)) is not None and spans.accepts(winner.volume)
            }
        return or_(predicate, SearchDocument.id.in_(documents.values())) if documents else predicate

    async def _fill_spans(self, hits: tuple[SearchHit, ...], spans: SpanQuery | None) -> tuple[SearchHit, ...]:
        """Read the ranges of the page's multi-size records as last published, holders by ID only.

        Only a searched size has its volume here; `SearchService` measures the rest.
        """
        ids = [hit.record_id for hit in hits if isinstance(hit, MultiSizeSearchHit)]
        if not ids:
            return hits
        store = PostgresMultiSizeRecords(self._active_session)
        records = await store.get_many(ids)
        opening = spans.opening if spans is not None else None
        winners = await store.winners_at(records.values(), opening) if opening is not None else {}

        def fill(hit: MultiSizeSearchHit) -> MultiSizeSearchHit:
            record = records[hit.record_id]
            regions = record.result.regions
            if opening is not None:
                region, winner = record.result.at(opening), winners.get(record.id)
                size = winner.volume if winner is not None else None
                volume = None if size is None else VolumeRange(size, size)
                ranges = () if region is None else (SpanRange(region, volume=volume),)
            else:
                ranges = tuple(SpanRange(region) for region in sorted(regions, key=lambda region: region.domain.origin))
            return replace(hit, edition=record.query.edition, release=record.release, opening=opening, ranges=ranges)

        return tuple(fill(hit) if isinstance(hit, MultiSizeSearchHit) else hit for hit in hits)

    @staticmethod
    async def _with_variants(
        session: AsyncSession, hits: tuple[SearchHit, ...], families: _Families, pager: ResultPager
    ) -> tuple[SearchHit, ...]:
        """Name the plainest variants of the page's records."""
        records = [hit for hit in hits if isinstance(hit, RecordSearchHit | MultiSizeSearchHit)]
        documents = select(SearchDocument.id, SearchDocument.resource_kind, SearchDocument.source_key).where(
            SearchDocument.id.in_(families.variants),
            SearchDocument.source_key.in_([hit.source_id for hit in records]),
        )
        others = {(kind, key): families.variants[id_] for id_, kind, key in await session.execute(documents)}
        shown = [id_ for ids in others.values() for id_ in ids[:_SHOWN_VARIANTS]]
        variants: dict[int, RecordVariant] = {}
        releases = await pager.named_releases(shown)
        loaded = select(SearchDocument).options(*HIT_COLUMNS).where(SearchDocument.id.in_(shown))
        for document in await session.scalars(loaded):
            hit = document_hit(document, None, release=releases.get(document.id))
            assert isinstance(hit, RecordSearchHit | MultiSizeSearchHit), "Only records have families."
            release = families.members[document.id].release if isinstance(hit, MultiSizeSearchHit) else hit.release
            variants[document.id] = RecordVariant(hit.record_id, hit.catalogue_name, release)

        def fill(hit: SearchHit) -> SearchHit:
            if not isinstance(hit, RecordSearchHit | MultiSizeSearchHit):
                return hit
            ids = others.get((hit.resource_kind, hit.source_id), [])
            return replace(
                hit,
                variants=tuple(variants[id_] for id_ in ids[:_SHOWN_VARIANTS]),
                more_variants=len(ids) > _SHOWN_VARIANTS,
            )

        return tuple(fill(hit) for hit in hits)

    @override
    async def suggest(self, query: SearchQuery, *, limit: int) -> tuple[str, ...]:
        """Suggest titles in any indexed language."""
        text = _ranking_text(query)
        if not text:
            return ()
        session = await self._session()
        titles = await title_matches(session, text)
        # Many builds share a category. The text endpoint needs one suggestion
        # per title even when the first page of builds all have the same name.
        score = func.max(titles.c.score).label("score")
        distinct_titles = (
            select(func.min(SearchDocument.id).label("id"), score)
            .join(SearchDocument.content)
            .join(titles, titles.c.document_id == SearchDocument.id)
            .where(_visible_builds(_PUBLIC_BUILD_STATUSES))
            .group_by(SearchDocumentContent.title)
            .order_by(score.desc(), SearchDocumentContent.title)
            .limit(limit)
            .subquery()
        )
        statement = (
            select(SearchDocumentContent.title, SearchDocumentContent.document_data["title_parts"].label("parts"))
            .join(distinct_titles, distinct_titles.c.id == SearchDocumentContent.document_id)
            .order_by(distinct_titles.c.score.desc(), SearchDocumentContent.title)
        )
        rows = await session.execute(statement)
        labels = (FormattedTitle.from_parts(row.parts).render().inline if row.parts else row.title for row in rows)
        return tuple(dict.fromkeys(labels))

    async def _session(self) -> AsyncSession:
        """Return the active session, planning the rest of its transaction's statements for their actual terms.

        PostgreSQL reuses one plan for a prepared statement it has seen five times. That plan
        cannot tell a rare term from one in every title, and can take seconds instead of milliseconds.
        """
        session = self._active_session()
        await session.execute(sql_text("SET LOCAL plan_cache_mode = force_custom_plan"))
        return session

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
        families: _Families,
    ) -> tuple[dict[int, RankedCandidate], tuple[str, ...], bool]:
        """Collect candidates and score the evidence for each distinct document.

        Each branch contributes at most `_CANDIDATE_LIMIT` documents. Only these
        candidates are paged, so pagination ends at the documents we actually
        ranked even when more match the filters. Collapsing variants reads more
        documents and fills `families`.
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
        limit = _FAMILY_POOL if request.collapse_variants else _CANDIDATE_LIMIT
        lookups = _clue_lookups(text, pager.expansion)
        if (score := _full_text_score(text, lookups, pager.expansion)) is not None:
            branches[RankingBranch.FULL_TEXT] = await self._candidate_rows(
                session, predicate, score.desc(), heading_terms, limit=limit, score=score
            )
        if query.build_id is not None:
            # Look the build up by itself, since text matches could fill the other branches.
            branches[RankingBranch.BUILD_ID] = await self._candidate_rows(
                session, predicate & _has_build_id(query.build_id), SearchDocument.id.asc(), heading_terms
            )
        if record_query and heading_terms:
            # A holder can match the same words as a category. Prefer records whose own
            # heading has every word, and among those the most general category.
            branches[RankingBranch.RECORD_TITLE] = await self._candidate_rows(
                session,
                predicate
                & (SearchDocument.resource_kind == "record")
                & SearchDocument.heading_terms.contains(heading_terms),
                func.cardinality(SearchDocument.heading_terms).asc(),
                heading_terms,
                # Select candidates in browse order before the branch limit cuts off equally relevant headings.
                by_category=request.scope is SearchScope.RECORDS and not request.group_by_build,
                limit=limit,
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
        bounded = any(
            len(found) == (_CANDIDATE_LIMIT if branch is RankingBranch.SEMANTIC else limit)
            for branch, found in branches.items()
        )
        if request.collapse_variants:
            ids = {candidate.id for found in branches.values() for candidate in found if candidate.kind != "build"}
            families.members = await family_members(session, ids)
            branches = families.collapse(branches)
            bounded |= any(len(found) == _CANDIDATE_LIMIT for found in branches.values())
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
        relevance = await self._relevance(session, request, lookups, pager.expansion)
        ranked = {}
        for key, found in sources.items():
            score = relevance.score(evidence[key], semantic=semantic.get(key, 0.0))
            if RankingBranch.EXACT in found:
                score *= 1.25
            if RankingBranch.RECORD_TITLE in found:
                score *= 1.12
            if RankingBranch.BUILD_ID in found:
                score += _BUILD_ID_SCORE
            ranked[key] = RankedCandidate(key, score, tuple(found))
        return ranked, warnings, bounded

    @staticmethod
    async def _relevance(
        session: AsyncSession,
        request: SearchRequest,
        lookups: dict[str, ColumnElement[bool]],
        expansion: TermExpansion,
    ) -> Relevance:
        """Measure document frequency before applying this query's filters or candidate budget."""
        if len(lookups) <= 1 or len(lookups) > 16:
            return Relevance(dict.fromkeys(lookups, 1.0))
        visible = visible_documents(request.scope, statuses=request.visible_statuses)
        total, frequencies = 0, dict[str, int]()
        if request.scope in (SearchScope.ALL, SearchScope.RECORDS):
            # Nearly every document is a record, so frequencies in the whole index stand for both scopes.
            total, frequencies = await common_word_counts(session, lookups, expansion)
        if not total:
            total = await session.scalar(select(func.count()).where(visible)) or 0
        rare = {word: hit for word, hit in lookups.items() if word not in frequencies}
        if rare:
            counts = select(*(func.count().filter(hit) for hit in rare.values())).where(visible, or_(*rare.values()))
            frequencies |= dict(zip(rare, (await session.execute(counts)).one(), strict=True))
        # An estimated total can trail the exact count of a word in a growing index.
        total = max(total, *frequencies.values())
        # Scoring compares the order of words in a value with their order here.
        return Relevance.from_counts(total, {word: frequencies[word] for word in lookups})

    async def _candidate_rows(
        self,
        session: AsyncSession,
        predicate: ColumnElement[bool],
        order: ColumnElement[Any],
        heading_terms: list[str],
        *,
        by_category: bool = False,
        limit: int = _CANDIDATE_LIMIT,
        score: ColumnElement[Any] | None = None,
    ) -> tuple[_Candidate, ...]:
        exact = SearchDocument.heading_terms == heading_terms
        # Each matched word adds whole points to a score, and where it matched a fraction.
        matched = literal(0) if score is None else func.floor(score)
        statement = select(SearchDocument.id, SearchDocument.resource_kind, exact, matched).where(predicate)
        ordering = [exact.desc(), order, SearchDocument.resource_kind, SearchDocument.source_key]
        if by_category:
            ordering.insert(1, SearchDocument.catalogue_order.asc())
        statement = statement.order_by(*ordering).limit(limit)
        return tuple(
            _Candidate(key, kind, heading=heading, matched=words)
            for key, kind, heading, words in await session.execute(statement)
        )

    async def _semantic_candidates(
        self,
        session: AsyncSession,
        predicate: ColumnElement[bool],
        embedding: QueryEmbedding,
    ) -> tuple[_Candidate, ...]:
        distance = SearchDocumentContent.embedding.cosine_distance(embedding.vector)
        # Choose the nearest documents across the index first, then apply filters.
        # A restrictive filter can therefore leave fewer than the candidate limit.
        nearest = (
            select(SearchDocumentContent.document_id, distance.label("distance"))
            .where(
                SearchDocumentContent.embedding.is_not(None), SearchDocumentContent.embedding_model == embedding.model
            )
            .order_by(distance)
            .limit(_CANDIDATE_LIMIT)
            .subquery()
        )
        statement = (
            select(SearchDocument.id, SearchDocument.resource_kind, nearest.c.distance)
            .join(nearest, SearchDocument.id == nearest.c.document_id)
            .where(predicate)
            .order_by(nearest.c.distance)
        )
        return tuple(
            _Candidate(key, kind, similarity=1 - float(distance))
            for key, kind, distance in await session.execute(statement)
        )


def _span_includes(opening: Opening) -> ColumnElement[bool]:
    """Whether a multi-size record's sizes include an opening, as `OpeningSpan.contains` decides."""
    width, height, depth = opening
    span = SearchDocumentContent.document_data["span"]
    shape, size = span["shape"].astext, span["size"].astext
    return and_(
        span["depth"].astext == str(depth),
        or_(
            and_(shape == SpanShape.HEIGHT, size == str(height)),
            and_(shape == SpanShape.WIDTH, size == str(width)),
            shape.in_((SpanShape.SQUARE, SpanShape.ANY) if width == height else (SpanShape.ANY,)),
        ),
    )


def visible_documents(
    scope: SearchScope, *, statuses: frozenset[str] | None = None, include_retired: bool = False
) -> ColumnElement[bool]:
    """Restrict results and indexed completions to the same catalogue, without records over many sizes."""
    kind = SearchDocument.resource_kind
    if scope is SearchScope.METADATA:
        return kind.not_in(("record", "span", "build"))
    predicate: ColumnElement[bool] = kind != "span"
    if scope is SearchScope.RECORDS:
        predicate = kind == "record"
    elif scope is SearchScope.BUILDS:
        predicate = kind == "build"
    if scope is not SearchScope.RECORDS:
        predicate &= _visible_builds(_PUBLIC_BUILD_STATUSES if statuses is None else statuses)
    if scope is not SearchScope.BUILDS and not include_retired:
        predicate &= or_(kind != "record", SearchDocument.status == "current")
    return predicate


def _has_build_id(build_id: int) -> ColumnElement[bool]:
    return and_(SearchDocument.resource_kind == "build", SearchDocument.source_key == str(build_id))


def _visible_builds(statuses: frozenset[str]) -> ColumnElement[bool]:
    """Restrict build statuses while leaving records and metadata eligible."""
    return or_(
        SearchDocument.resource_kind != "build",
        func.lower(SearchDocument.status).in_(sorted(status.casefold() for status in statuses)),
    )


def _clue_lookups(text: str, expansion: TermExpansion) -> dict[str, ColumnElement[bool]]:
    return {word: clue_lookup(word, expansion) for word in dict.fromkeys(clues(text))}


def _full_text_score(
    text: str, lookups: dict[str, ColumnElement[bool]], expansion: TermExpansion
) -> ColumnElement[Any] | None:
    """Rank documents by how many words of `text` they match, then by where they match them."""
    if (ranking := rank_query(text)) is None:
        return None
    # Give complete matches a chance to enter the pool even when the
    # rarest word only matched through spelling correction.
    vector = SearchDocument.search_vector
    score: ColumnElement[Any] = func.ts_rank(vector, ranking, 32)
    if expansion.close:
        # A typo-only hit still competes on which fields it matched.
        expanded = rank_query(text, expansion)
        score = case((vector.bool_op("@@")(ranking), 1.0 + score), else_=func.ts_rank(vector, expanded, 32))
    if 1 < len(lookups) <= 16:
        for hit in lookups.values():
            score = score + case((hit, 2.0), else_=0.0)
    return score


def _ranking_text(query: SearchQuery) -> str:
    values: list[str] = []
    for expression in positive_text_expressions(query):
        if isinstance(expression, TextExpression):
            values.append(expression.value)
        elif not isinstance(expression.value, bool | int | float):
            values.append(str(expression.value))
    return " ".join(values)
