"""Turn the documents that match a search into one ordered page of results.

A result unit is what one row of a results page stands for. Without grouping,
every matching document is its own unit. With `SearchRequest.group_by_build`, a
matching record is replaced by the builds that hold it, so a build that holds
several matching records, or matches in its own right as well, appears once.
"""

import re
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import replace
from typing import Any

from sqlalchemy import BigInteger, Text, case, cast, func, literal, null, or_, select, union_all
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased, joinedload, load_only
from sqlalchemy.sql.elements import ColumnElement
from sqlalchemy.sql.selectable import CTE

from squid.core.pagination import MAX_PAGE_OFFSET
from squid.core.records.domain.models import RecordRelease
from squid.core.records.infrastructure.reads import RecordCategory, RecordVersionAlias
from squid.core.search.application.explanation import explain
from squid.core.search.application.ports import SearchSlice
from squid.core.search.application.query_analysis import mentions_field, positive_text_expressions, tag_keywords
from squid.core.search.application.ranking import RankedCandidate, RankingBranch
from squid.core.search.application.results import (
    BuildSearchHit,
    MetadataSearchHit,
    MultiSizeSearchHit,
    RecordDocumentKey,
    RecordSearchHit,
    SearchHit,
)
from squid.core.search.domain import (
    FieldDefinition,
    FieldExpression,
    FieldType,
    FieldValue,
    SearchEvidence,
    SearchMatch,
    SearchQuery,
    SearchRequest,
    SearchScope,
    SortDirection,
    TextExpression,
)
from squid.core.search.domain.query import has_holder_clauses, query_leaves
from squid.core.search.domain.text import TermExpansion, normalize_text, terms
from squid.core.search.infrastructure.compiler import (
    compile_holder_query,
    compile_query,
    matches_implying_tag,
    matching_holder,
    rank_query,
    restriction_names,
)
from squid.core.search.infrastructure.hits import document_hit, public_identity
from squid.core.search.models import SearchDocument, SearchDocumentContent, SearchValue
from squid.core.versions.models import Version

# Ranking is complete when these documents are read. Hydrate only what document_hit consumes.
HIT_COLUMNS = (
    load_only(
        SearchDocument.id,
        SearchDocument.resource_kind,
        SearchDocument.source_key,
        SearchDocument.status,
        raiseload=True,
    ),
    joinedload(SearchDocument.content, innerjoin=True).load_only(
        SearchDocumentContent.title,
        SearchDocumentContent.subtitle,
        SearchDocumentContent.description,
        SearchDocumentContent.document_data,
        raiseload=True,
    ),
)

COUNT_AHEAD = 1_000
"""How many units past a page's offset its total counts before it becomes a lower bound."""

type ResultOrder = Mapping[int, RankedCandidate] | FieldDefinition | None
"""How result units are ordered.

Relevance candidates by document ID order units by their best score and
leave out documents that are not candidates. A field definition sorts by that
field in the direction of `SearchRequest.sort`. None uses title order.
"""


class ResultPager:
    """Map matching documents to result units, page the units in SQL, and load their hits.

    Units are ordered, sliced, and counted up to `COUNT_AHEAD` past the page before
    any document is loaded, so the total and the offsets refer to units rather than
    to matching documents. Ties
    in the requested order are broken by title and then by the unit's document ID.

    When grouping, indexed holder IDs connect records to build documents. Visibility
    applies to each holder, including ties, and a record without a visible holder
    produces no result. Record details are loaded separately for the page's
    builds, so a bounded relevance pool does not truncate a build's records.
    """

    def __init__(
        self, session: AsyncSession, request: SearchRequest, query: SearchQuery, expansion: TermExpansion
    ) -> None:
        self.session = session
        self.request = request
        self.query = query
        self.expansion = expansion
        self._explained: dict[int, SearchEvidence] = {}
        self.holder_filters = has_holder_clauses(query)
        self.statuses = request.visible_statuses if request.visible_statuses is not None else frozenset({"approved"})

    async def page(
        self, predicate: ColumnElement[bool], order: ResultOrder, *, warnings: tuple[str, ...] = ()
    ) -> SearchSlice:
        """Return one page of units, locating the anchor in the same order used for paging."""
        ranked = None if order is None or isinstance(order, FieldDefinition) else order
        if ranked is not None and not ranked:
            return SearchSlice((), 0, warnings)
        matches = self._units(predicate)
        units = matches
        if ranked is not None:
            units = select(matches).where(matches.c.document_id.in_(ranked)).cte("ranked_units")
        category_order = (
            self.request.scope is SearchScope.RECORDS
            and not self.request.group_by_build
            and not isinstance(order, FieldDefinition)
        )
        requested_sizes = (
            {
                term
                for clause in positive_text_expressions(self.query)
                if isinstance(clause, TextExpression)
                for term in terms(clause.value)
                if re.fullmatch(r"[0-9]+x[0-9]+(?:x[0-9]+)?", term)
            }
            if category_order and ranked
            else set()
        )
        if category_order:
            # One record document is one result. Title order walks an index, so a page
            # reads only the records before it.
            statement = select(units.c.unit_id, units.c.unit_title.label("title"), units.c.category_order)
            if requested_sizes:
                # Preserve documents whose category is missing.
                content = SearchDocumentContent
                category_id = content.document_data["category_id"].astext.cast(BigInteger)
                statement = statement.join(content, content.document_id == units.c.document_id).outerjoin(
                    RecordCategory, RecordCategory.id == category_id
                )
        else:
            statement = select(units.c.unit_id, func.min(units.c.unit_title).label("title")).group_by(units.c.unit_id)
        if ranked is not None:
            # A grouped unit ranks as its best document.
            score = case({key: value.score for key, value in ranked.items()}, value=units.c.document_id, else_=0.0)
            statement = statement.add_columns((score if category_order else func.max(score)).label("order_value"))
        elif isinstance(order, FieldDefinition) and order.name == "title":
            statement = statement.add_columns(func.min(units.c.unit_title).label("order_value"))
        elif isinstance(order, FieldDefinition):
            sorted_by = (SearchValue.document_id == units.c.document_id) & (SearchValue.field_name == order.storage)
            if "holder_id" in units.c:
                # A tied record indexes every holder's measurements. Sort each build by its own.
                sorted_by &= SearchValue.holder_build_id.is_(None) | (SearchValue.holder_build_id == units.c.holder_id)
            statement = statement.outerjoin(SearchValue, sorted_by).add_columns(
                self._sort_value(order).label("order_value")
            )
        if requested_sizes:
            statement = statement.add_columns(RecordCategory.door_size.in_(requested_sizes).label("size_match"))
        paged = statement.cte("result_units")
        ordering: list[ColumnElement[Any]] = [paged.c.title, paged.c.unit_id]
        if category_order:
            ordering.insert(0, paged.c.category_order)
        if ranked is not None:
            ordering = [paged.c.order_value.desc(), *ordering]
        elif order is not None:
            value = paged.c.order_value
            # Units without the sort field come last in either direction.
            ordering = [value.is_(None), value.desc() if self._descending else value.asc(), *ordering]
        if category_order and ranked:
            # When every query term names the category, prefer simpler categories. Hits
            # found through descriptions or holder titles keep their relevance order.
            headings = [key for key, candidate in ranked.items() if RankingBranch.RECORD_TITLE in candidate.branches]
            if headings:
                ordering.insert(0, case((paged.c.unit_id.in_(headings), paged.c.category_order)).asc().nulls_last())
            if requested_sizes:
                ordering.insert(0, paged.c.size_match.desc().nulls_last())
        offset = literal(self.request.offset)
        anchor = self.request.anchor
        if anchor is not None:
            positions = select(paged.c.unit_id, func.row_number().over(order_by=ordering).label("position")).cte()
            keys = [anchor.source_id]
            if (record := RecordDocumentKey.parse(anchor.source_id)) is not None:
                # A release with the all-time holders has no document of its own.
                keys.append(str(RecordDocumentKey(record.record_id)))
            target = (
                select(SearchDocument.id)
                .where(SearchDocument.resource_kind == anchor.resource_kind, SearchDocument.source_key.in_(keys))
                .order_by((SearchDocument.source_key == anchor.source_id).desc())
                .limit(1)
            )
            if anchor.resource_kind == "record" and self.request.group_by_build:
                target = select(units.c.unit_id).where(units.c.document_id.in_(target))
            position = select(func.min(positions.c.position)).where(positions.c.unit_id.in_(target)).scalar_subquery()
            size = self.request.page_size
            aligned = (position - 1) // size * size
            offset = case((aligned <= MAX_PAGE_OFFSET, aligned), else_=offset)
        rows = (
            await self.session.execute(
                select(paged, offset.label("page_offset"))
                .order_by(*ordering)
                .offset(offset)
                .limit(self.request.page_size + 1)
            )
        ).all()
        if not rows:
            if not self.request.offset:
                return SearchSlice((), 0, warnings)
            total, bounded = await self._count(paged, self.request.offset)
            return SearchSlice((), total, warnings, total_is_bounded=bounded)
        page_offset = rows[0].page_offset
        # A nonempty final page gives the exact total without repeating the search.
        if len(rows) <= self.request.page_size:
            total, bounded = page_offset + len(rows), False
        else:
            rows = rows[:-1]
            total, bounded = await self._count(paged, page_offset)
        unit_ids = [row.unit_id for row in rows]
        documents = {
            document.id: document
            for document in (
                await self.session.scalars(
                    select(SearchDocument).options(*HIT_COLUMNS).where(SearchDocument.id.in_(unit_ids))
                )
            ).all()
        }
        scores = {row.unit_id: float(row.order_value) if ranked is not None else None for row in rows}
        if not self.request.group_by_build:
            preferred_holders: dict[int, int | None] = {}
            if self.holder_filters:
                rows = await self.session.execute(
                    select(SearchDocument.id, matching_holder(self.query, self.expansion)).where(
                        SearchDocument.id.in_(unit_ids), SearchDocument.resource_kind == "record"
                    )
                )
                preferred_holders = {document_id: holder_id for document_id, holder_id in rows}
            evidence = await self._evidence(documents.values())
            releases = await self.named_releases(unit_ids)
            hits = tuple(
                replace(
                    document_hit(
                        documents[unit_id],
                        scores[unit_id],
                        holder_id=preferred_holders.get(unit_id),
                        release=releases.get(unit_id),
                    ),
                    evidence=evidence[unit_id],
                )
                for unit_id in unit_ids
            )
            return SearchSlice(hits, total, warnings, page_offset, bounded)
        # Use every match rather than the ranked ones, so a hit also lists matches outside the candidate pool.
        grouped_hits = await self._grouped_hits(matches, unit_ids, documents, scores, ranked or {})
        return SearchSlice(grouped_hits, total, warnings, page_offset, bounded)

    async def named_releases(self, document_ids: Sequence[int]) -> dict[int, RecordRelease]:
        """Find the release the query names among those each all-time document covers."""
        if self.query.expression is None:
            return {}
        named = {
            str(leaf.value)
            for _, leaf in query_leaves(self.query.expression)
            if isinstance(leaf, FieldExpression) and leaf.stored()[0] in ("record_version", "version_scope")
        }
        if not named or "all_time" in named:
            return {}
        alias = RecordVersionAlias
        targets = select(alias.version_id).where(alias.name.in_(named))
        rows = await self.session.execute(
            select(SearchValue.document_id, Version)
            .join(Version, SearchValue.normalized_text == Version.id.cast(Text))
            .where(
                SearchValue.document_id.in_(document_ids),
                SearchValue.field_name == "record_version",
                or_(Version.id.in_(targets), Version.id.cast(Text).in_(named)),
            )
            .order_by(Version.sort_order)
        )
        return {document_id: RecordRelease.from_version(version.id, version.release) for document_id, version in rows}

    async def _count(self, units: CTE, offset: int) -> tuple[int, bool]:
        """Count units up to `COUNT_AHEAD` past `offset`, and whether more may follow.

        An exact count reads every match. A broad filter can match most records, so
        stopping early keeps a page turn from costing as much as the whole result.
        """
        limit = offset + COUNT_AHEAD + 1
        counted = await self.session.scalar(
            select(func.count()).select_from(select(units.c.unit_id).limit(limit).subquery())
        )
        if counted == limit:
            return offset + COUNT_AHEAD, True
        return counted or 0, False

    @property
    def _descending(self) -> bool:
        return self.request.sort is not None and self.request.sort.direction is SortDirection.DESCENDING

    def _sort_value(self, field: FieldDefinition) -> ColumnElement[Any]:
        """Aggregate a unit's values for the sort field into the one it is ordered by.

        A unit can have several values, either as repeated field values in one document
        or across the records of a build. Ascending order uses the smallest and
        descending order the largest. Aggregating also keeps a unit from appearing
        once per value, which would shift page offsets.
        """
        value = {
            FieldType.TEXT: func.lower(SearchValue.text_value),
            FieldType.NUMBER: SearchValue.numeric_value,
            FieldType.TIMESTAMP: SearchValue.timestamp_value,
            FieldType.BOOLEAN: SearchValue.boolean_value,
        }[field.value_type]
        if field.value_type is FieldType.BOOLEAN:
            # PostgreSQL has no min/max over boolean; these are the same aggregates on false < true.
            return func.bool_or(value) if self._descending else func.bool_and(value)
        return func.max(value) if self._descending else func.min(value)

    async def _grouped_hits(
        self,
        matches: CTE,
        unit_ids: list[int],
        documents: Mapping[int, SearchDocument],
        scores: Mapping[int, float | None],
        ranked: Mapping[int, RankedCandidate],
    ) -> tuple[SearchHit, ...]:
        """Load build and metadata hits with the documents that matched and the builds' records."""
        contributions: dict[int, list[SearchDocument]] = defaultdict(list)
        if self.request.scope is SearchScope.BUILDS:
            for unit_id, document in documents.items():
                contributions[unit_id].append(document)
        else:
            rows = (
                await self.session.execute(
                    select(matches.c.unit_id, SearchDocument)
                    .options(
                        load_only(
                            SearchDocument.id, SearchDocument.resource_kind, SearchDocument.source_key, raiseload=True
                        )
                    )
                    .join(SearchDocument, SearchDocument.id == matches.c.document_id)
                    .where(matches.c.unit_id.in_(unit_ids))
                    .distinct()
                )
            ).all()
            for unit_id, document in rows:
                contributions[unit_id].append(document)
        titles = {doc.source_key: doc.content.title for doc in documents.values() if doc.resource_kind == "build"}
        records, remaining = await self.related_records(titles, ranked)
        evidence = await self._evidence(documents.values())
        hits: list[SearchHit] = []
        for unit_id in unit_ids:
            hit = document_hit(documents[unit_id], scores[unit_id])
            sources = tuple(
                self._match(source, ranked.get(source.id))
                for source in sorted(contributions[unit_id], key=lambda item: (item.resource_kind, item.source_key))
            )
            if isinstance(hit, BuildSearchHit):
                hits.append(
                    replace(
                        hit,
                        records=records.get(hit.source_id, ()),
                        remaining_records=remaining.get(hit.source_id, 0),
                        matches=sources,
                        evidence=evidence[unit_id],
                    )
                )
            elif isinstance(hit, MetadataSearchHit | MultiSizeSearchHit):
                hits.append(
                    replace(hit, evidence=evidence[unit_id])
                    if isinstance(hit, MultiSizeSearchHit)
                    else replace(hit, matches=sources, evidence=evidence[unit_id])
                )
        return tuple(hits)

    async def _evidence(self, documents: Iterable[SearchDocument]) -> dict[int, SearchEvidence]:
        """Explain each document with its indexed values; a document that matched only as a holder has none."""
        kinds = {doc.id: doc.resource_kind for doc in documents if doc.id not in self._explained}
        if kinds:
            await self.explain_candidates(kinds)
        return self._explained

    async def explain_candidates(self, kinds: Mapping[int, str]) -> dict[int, SearchEvidence]:
        """Batch candidate values once and retain their evidence through paging."""
        if not kinds:
            return {}
        if self.query.expression is None:
            self._explained.update(dict.fromkeys(kinds, SearchEvidence()))
            return self._explained
        values: dict[int, list[FieldValue]] = {document_id: [] for document_id in kinds}
        # Restrict to the candidate IDs before inspecting vectors. A generic
        # plan using the global term GIN index can scan the entire catalogue
        # for common words such as "door".
        lookup = (
            rank_query(self.query.expression.value, self.expansion)
            if isinstance(self.query.expression, TextExpression)
            else None
        )
        if lookup is not None:
            selected = (
                select(SearchValue)
                .where(SearchValue.document_id.in_(kinds))
                .cte("candidate_values")
                .prefix_with("MATERIALIZED")
            )
            source = aliased(SearchValue, selected)
        else:
            source = SearchValue
        statement = select(
            source.document_id,
            source.field_name,
            source.holder_build_id,
            source.locale,
            source.text_value,
            source.numeric_value,
            source.timestamp_value,
            source.boolean_value,
        ).order_by(source.document_id, source.field_name, source.ordinal)
        if lookup is None:
            statement = statement.where(source.document_id.in_(kinds))
        else:
            statement = statement.where(
                source.term_vector.bool_op("@@")(lookup) | (source.field_name == "category_tag_id")
            )
        rows = await self.session.execute(statement)
        for document_id, name, holder_id, locale, *typed_values in rows:
            value = next(value for value in typed_values if value is not None)
            values[document_id].append(FieldValue(name, value, holder_id, locale))
        # Older projections carry their own spellings. Expand shared names only
        # for the records on this page that need them.
        record_ids = [
            i for i, kind in kinds.items() if kind == "record" and not any(v.field == "restriction" for v in values[i])
        ]
        if record_ids:
            tags = {i: [v.value for v in values[i] if v.field == "category_tag_id"] for i in record_ids}
            names = restriction_names()
            spellings: dict[object, list[FieldValue]] = defaultdict(list)
            for tag_id, spelling, locale in await self.session.execute(
                select(names.c.tag_id, names.c.text_value, names.c.locale)
                .where(names.c.tag_id.in_({tag for found in tags.values() for tag in found}))
                .order_by(names.c.text_value)
            ):
                spellings[tag_id].append(FieldValue("restriction", spelling, locale=locale))
            for document_id, found in tags.items():
                values[document_id].extend(spelling for tag in found for spelling in spellings[tag])
        inherited: dict[int, tuple[FieldValue, ...]] = {}
        if "record" in kinds.values() and any(
            mentions_field(self.query, field) for field in ("version_scope", "record_version")
        ):
            # Alias targets move independently of the indexed release. Resolve
            # them here too, or the explainer will discard valid text matches.
            aliases: dict[str, list[FieldValue]] = defaultdict(list)
            for version, alias in await self.session.execute(
                select(RecordVersionAlias.version_id, RecordVersionAlias.name).where(
                    RecordVersionAlias.version_id.is_not(None)
                )
            ):
                aliases[str(version)].append(FieldValue("record_version", alias))
                if alias == "up_to_date":
                    aliases[str(version)].append(FieldValue("version_scope", alias))
            for doc_id, fields in values.items():
                inherited[doc_id] = tuple(
                    alias
                    for field in fields
                    if field.field == "record_version"
                    for alias in aliases.get(str(field.value), ())
                )
        build_ids = [document_id for document_id, kind in kinds.items() if kind == "build"]
        if build_ids and (keywords := tag_keywords(self.query)):
            matched = await self.session.execute(
                select(
                    SearchDocument.id, *(matches_implying_tag(field, normalize_text(text)) for field, text in keywords)
                ).where(SearchDocument.id.in_(build_ids))
            )
            for document_id, *matches in matched:
                inherited[document_id] = tuple(
                    FieldValue(field, text) for (field, text), match in zip(keywords, matches, strict=True) if match
                )
        self._explained.update(
            {
                document_id: explain(
                    self.query,
                    document_values,
                    record=kinds[document_id] == "record",
                    expansion=self.expansion,
                    inherited_keywords=inherited.get(document_id, ()),
                )
                or SearchEvidence()
                for document_id, document_values in values.items()
            }
        )
        return self._explained

    def _units(self, predicate: ColumnElement[bool]) -> CTE:
        """Pair each matching document with the unit it contributes to.

        A unit is identified by the ID of the document it is displayed as. A build
        can therefore appear in several rows: once for itself and once for each
        matching record it holds.
        """
        document = SearchDocument
        own = select(
            document.id.label("unit_id"),
            document.id.label("document_id"),
            document.normalized_title.label("unit_title"),
        ).where(predicate)
        if not self.request.group_by_build and self.request.scope is SearchScope.RECORDS:
            own = own.add_columns(document.catalogue_order.label("category_order"))
        if not self.request.group_by_build or self.request.scope is SearchScope.BUILDS:
            return own.cte("matches")
        build = aliased(SearchDocument)
        holder = SearchValue
        statuses = sorted(status.casefold() for status in self.statuses)
        # In record scope the result is headed by its best record, so it sorts by record title.
        record_title = (
            document.normalized_title if self.request.scope is SearchScope.RECORDS else build.normalized_title
        )
        held = (
            select(
                build.id.label("unit_id"),
                document.id.label("document_id"),
                record_title.label("unit_title"),
                holder.holder_build_id.label("holder_id"),
            )
            .select_from(document)
            .join(
                holder,
                (holder.document_id == document.id) & (holder.field_name == "holder"),
            )
            .join(
                build,
                (build.resource_kind == "build") & (build.source_key == holder.text_value),
            )
            .where(predicate, document.resource_kind == "record", func.lower(build.status).in_(statuses))
        )
        if self.holder_filters:
            held = held.where(compile_holder_query(self.query, holder.holder_build_id, self.expansion))
        own = own.add_columns(cast(null(), holder.holder_build_id.type).label("holder_id"))
        return union_all(own.where(document.resource_kind != "record"), held).cte("matches")

    async def related_records(
        self, build_titles: Mapping[str, str], ranked: Mapping[int, RankedCandidate]
    ) -> tuple[dict[str, tuple[RecordSearchHit, ...]], dict[str, int]]:
        if not build_titles:
            return {}, {}
        holder = SearchValue
        membership = (
            select(SearchDocument.id, holder.text_value.label("build_key"), holder.holder_build_id)
            .join(holder, (holder.document_id == SearchDocument.id) & (holder.field_name == "holder"))
            .where(SearchDocument.resource_kind == "record", holder.text_value.in_(build_titles))
        )
        remaining: dict[str, int] = {}
        limit = self.request.related_record_limit
        if limit is None:
            statement = membership.with_only_columns(SearchDocument, holder.text_value, literal(0))
            holder_id = holder.holder_build_id
        else:
            # Only builds rank in build scope. Break ties between their related
            # records by public key, in the same order as the full result.
            position = func.row_number().over(
                partition_by=holder.text_value, order_by=SearchDocument.source_key.collate("C")
            )
            size = func.count().over(partition_by=holder.text_value)
            numbered = membership.add_columns(position.label("position"), size.label("size")).subquery()
            statement = (
                select(SearchDocument, numbered.c.build_key, numbered.c.size)
                .join(numbered, numbered.c.id == SearchDocument.id)
                .where(numbered.c.position <= limit)
            )
            holder_id = numbered.c.holder_build_id
        predicate = (
            compile_holder_query(self.query, holder_id, self.expansion)
            if self.holder_filters
            else compile_query(self.query, self.expansion)
        )
        evaluated = statement.options(*HIT_COLUMNS).add_columns(predicate.label("matched"))
        if self.request.scope is SearchScope.RECORDS:
            evaluated = evaluated.where(predicate)
        rows = (await self.session.execute(evaluated)).all()
        record_ids = {row[0].id for row in rows}
        if not record_ids:
            return {}, {}
        visible_holders: dict[int, list[int]] = defaultdict(list)
        ties = (
            await self.session.execute(
                select(holder.document_id, SearchDocument.source_key)
                .join(
                    SearchDocument,
                    (SearchDocument.resource_kind == "build") & (SearchDocument.source_key == holder.text_value),
                )
                .where(
                    holder.field_name == "holder",
                    holder.document_id.in_(record_ids),
                    func.lower(SearchDocument.status).in_(sorted(status.casefold() for status in self.statuses)),
                )
                .order_by(holder.document_id, holder.ordinal)
            )
        ).all()
        for document_id, source_key in ties:
            visible_holders[document_id].append(int(source_key))
        records: dict[str, list[RecordSearchHit]] = defaultdict(list)
        evidence = await self._evidence(row[0] for row in rows if row.matched)
        for row in rows:
            document, build_key, size, matched = row[0], row[1], row[2], row[3]
            if limit is not None:
                remaining[build_key] = max(0, size - limit)
            assert build_key is not None  # The query restricted these rows to the selected builds.
            candidate = ranked.get(document.id)
            hit = document_hit(document, candidate.score if candidate is not None else None, holder_id=int(build_key))
            assert isinstance(hit, RecordSearchHit)
            records[build_key].append(
                replace(
                    hit,
                    build_id=int(build_key),
                    build_title=build_titles[build_key],
                    holder_build_ids=tuple(visible_holders[document.id]),
                    holders=tuple(holder for holder in hit.holders if holder.build_id in visible_holders[document.id]),
                    matched=bool(matched) and self.request.scope is not SearchScope.BUILDS,
                    evidence=evidence[document.id] if matched else SearchEvidence(),
                )
            )
        return {
            key: tuple(
                sorted(
                    values,
                    key=lambda hit: (
                        not hit.matched,
                        -(hit.score or 0),
                        hit.source_id,
                    ),
                )
            )
            for key, values in records.items()
        }, remaining

    @staticmethod
    def _match(document: SearchDocument, candidate: RankedCandidate | None) -> SearchMatch:
        kind, source_id = public_identity(document)
        return SearchMatch(kind, source_id, tuple(branch.value for branch in candidate.branches) if candidate else ())
