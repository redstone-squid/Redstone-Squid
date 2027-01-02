"""Turn parsed search expressions into SQLAlchemy predicates with bound values.

Bare text matches a document's weighted vector, and a clause on a field matches
that field's values. Words become tsquery terms, ORed with the close spellings in
the search's TermExpansion; a quoted phrase must appear in order within one value;
a keyword compares the whole normalized value. Negated clauses never use close
spellings, so `NOT slime` excludes only what was typed.
"""

from itertools import pairwise
from re import fullmatch
from typing import cast

from sqlalchemy import Integer, Numeric, Text, and_, false, func, not_, null, or_, select, true
from sqlalchemy import cast as sql_cast
from sqlalchemy.dialects.postgresql import TSQUERY
from sqlalchemy.orm import aliased
from sqlalchemy.sql.elements import ColumnElement, SQLColumnExpression
from sqlalchemy.sql.selectable import ScalarSelect, Select, Subquery

from squid.core.builds.models import Build
from squid.core.records.infrastructure.reads import RecordVersionAlias
from squid.core.search.application.fields import DEFAULT_FIELD_REGISTRY
from squid.core.search.application.query_analysis import TAG_HIERARCHY_FIELDS, TextPlan, analyze
from squid.core.search.domain import (
    BooleanExpression,
    BooleanOperator,
    ComparisonOperator,
    FieldExpression,
    FieldType,
    NotExpression,
    PresenceExpression,
    QueryExpression,
    RangeValue,
    SearchQuery,
    TextExpression,
    TextMatch,
)
from squid.core.search.domain.query import ScalarValue, TypedValue, has_holder_clauses, typed_comparisons
from squid.core.search.domain.text import TermExpansion, is_cjk, normalize_text
from squid.core.search.models import SearchDocument, SearchDocumentContent, SearchValue
from squid.core.tags.models import TagAssignment, TagDefinition, TagImplication

_EXACT = TermExpansion()


def compile_query(query: SearchQuery, expansion: TermExpansion = _EXACT) -> ColumnElement[bool]:
    """Compile a parsed query into a predicate on SearchDocument; an empty query matches every document.

    User text only ever reaches the statement as bound values. Column and field
    names come from the field definitions the parser resolved.
    """
    if query.expression is None:
        return true()
    expression = query.expression
    ordinary = _Compiler(expansion).expression(expression)
    if not has_holder_clauses(query):
        return ordinary
    is_record = SearchDocument.resource_kind == "record"
    return or_(
        and_(not_(is_record), ordinary),
        and_(
            is_record,
            or_(
                matching_holder(query, expansion).is_not(None),
                _Compiler(expansion, on_record=True).expression(expression),
            ),
        ),
    )


def matching_holder(query: SearchQuery, expansion: TermExpansion = _EXACT) -> ScalarSelect[int | None]:
    """Select the first published holder that satisfies the record query."""
    holder = aliased(SearchValue)
    return (
        select(holder.holder_build_id)
        .where(
            holder.document_id == SearchDocument.id,
            holder.field_name == "holder",
            holder.holder_build_id.is_not(None),
            compile_holder_query(query, holder.holder_build_id, expansion),
        )
        .order_by(holder.ordinal)
        .limit(1)
        .correlate(SearchDocument)
        .scalar_subquery()
    )


def compile_holder_query(
    query: SearchQuery, holder_id: SQLColumnExpression[int | None], expansion: TermExpansion = _EXACT
) -> ColumnElement[bool]:
    """Match a record query for the given holder, keeping category clauses on the record."""
    if query.expression is None:
        return true()
    return _Compiler(expansion, on_record=True, holder_id=holder_id).expression(query.expression)


class _Compiler:
    def __init__(
        self,
        expansion: TermExpansion,
        *,
        on_record: bool = False,
        holder_id: SQLColumnExpression[int | None] | None = None,
    ) -> None:
        self._expansion = expansion
        self._on_record = on_record
        self._holder_id = holder_id

    def expression(self, expression: QueryExpression, *, negated: bool = False) -> ColumnElement[bool]:
        if isinstance(expression, TextExpression):
            return _text_predicate(
                expression.value, phrase=expression.phrase, expansion=self._fuzzy(negated), flexible=not negated
            )
        if isinstance(expression, NotExpression):
            return not_(self.expression(expression.operand, negated=not negated))
        if isinstance(expression, BooleanExpression):
            operands = tuple(self.expression(operand, negated=negated) for operand in expression.operands)
            return and_(*operands) if expression.operator is BooleanOperator.AND else or_(*operands)
        if self._on_record and expression.field.holder_scoped:
            return self._holder_measurement(expression)
        if isinstance(expression, PresenceExpression):
            storage = expression.field.storage
            present = _values(storage).exists()
            if storage == "restriction":
                present = or_(present, _record_restriction())
            return present if expression.is_set else not_(present)
        return self._field(expression, negated=negated)

    def _fuzzy(self, negated: bool) -> TermExpansion:
        return _EXACT if negated else self._expansion

    def _holder_measurement(self, expression: FieldExpression | PresenceExpression) -> ColumnElement[bool]:
        if self._holder_id is None:
            return cast(ColumnElement[bool], null())
        measurement = aliased(SearchValue)
        # A scalar subquery preserves SQL unknown for absent measurements, even under NOT.
        value = (
            select(measurement.numeric_value)
            .where(
                measurement.document_id == SearchDocument.id,
                measurement.holder_build_id == self._holder_id,
                measurement.field_name == expression.field.storage,
            )
            .correlate_except(measurement)
            .scalar_subquery()
        )
        if isinstance(expression, PresenceExpression):
            return value.is_not(None) if expression.is_set else value.is_(None)
        return _comparison(cast(ColumnElement[object], value), expression, expression.field.value_type)

    def _field(self, expression: FieldExpression, *, negated: bool) -> ColumnElement[bool]:
        """Compare one field's values. Each clause gets its own EXISTS: a document may
        satisfy two clauses through different values of the same field."""
        field = expression.field
        storage, stored_value = expression.stored()
        if storage == "record_version" or (storage == "version_scope" and stored_value == "up_to_date"):
            if expression.operator is not ComparisonOperator.EQUAL or not isinstance(stored_value, str):
                return false()
            # A document stores the release it reads, so an alias resolves to its current
            # targets here and moving it needs only the old and new targets reprojected.
            if stored_value == "all_time" or fullmatch(r"[0-9]{1,5}", stored_value):
                scope = SearchValue.normalized_text == normalize_text(stored_value)
            else:
                targets = select(sql_cast(RecordVersionAlias.version_id, Text)).where(
                    RecordVersionAlias.name == stored_value, RecordVersionAlias.version_id.is_not(None)
                )
                scope = SearchValue.normalized_text.in_(targets)
            return and_(SearchDocument.resource_kind.in_(("record", "span")), _values("record_version", scope).exists())
        if field.value_type is FieldType.TEXT:
            if expression.operator is not ComparisonOperator.EQUAL or isinstance(stored_value, RangeValue):
                return false()
            if field.text_match is TextMatch.WORDS:
                return _text_predicate(
                    str(stored_value), phrase=expression.phrase, expansion=self._fuzzy(negated), field=storage
                )
            name = normalize_text(str(stored_value))
            direct = _values(storage, SearchValue.normalized_text == name).exists()
            if storage == "restriction":
                direct = or_(direct, _record_restriction(name))
            if not self._on_record and storage in TAG_HIERARCHY_FIELDS:
                return or_(direct, matches_implying_tag(storage, name))
            return direct
        column = {
            FieldType.NUMBER: SearchValue.numeric_value,
            FieldType.TIMESTAMP: SearchValue.timestamp_value,
            FieldType.BOOLEAN: SearchValue.boolean_value,
        }[field.value_type]
        comparison = _comparison(cast(ColumnElement[object], column), expression, field.value_type, stored_value)
        return _values(storage, comparison).exists()


def _text_predicate(
    value: str, *, phrase: bool, expansion: TermExpansion, field: str | None = None, flexible: bool = False
) -> ColumnElement[bool]:
    """Apply the same clue requirements to all result sets, including counts and explicit sorts."""
    if not analyze(value).terms:
        return true()
    if phrase:
        return _contains(value, expansion, field, phrase=True)
    plan = TextPlan.from_text(value, flexible=flexible)

    def matches(word: str) -> ColumnElement[bool]:
        direct = _contains(word, expansion, field)
        if not flexible:
            return direct
        for change in expansion.boundaries:
            if change.text == value and word in change.words:
                direct |= _contains(" ".join(change.replacement), _EXACT, None, phrase=True)
        return direct

    predicates = [matches(word) for word in sorted(plan.required)]
    if plan.minimum:
        alternatives = [matches(word) for word in sorted(plan.optional)]
        # Keep a GIN-indexable disjunction before counting distinct satisfied clues.
        predicates.append(or_(*alternatives))
        if plan.minimum > 1:
            predicates.append(
                sum((sql_cast(test, Integer) for test in alternatives), sql_cast(0, Integer)) >= plan.minimum
            )
    return and_(*predicates)


def clue_query(value: str, expansion: TermExpansion, *, phrase: bool = False) -> ColumnElement[object]:
    analysis = analyze(value)
    cjk = any(is_cjk(term) for term in analysis.terms)
    if cjk or phrase:
        # A pair sits at the position of its first character, so overlapping pairs at
        # consecutive positions spell the run. Positions skip one between values, so
        # the words cannot be scattered across different titles or holders.
        paired = {index for start, _ in analysis.pairs for index in (start, start + 1)}
        keys = sorted((*analysis.pairs, *((i, term) for i, term in enumerate(analysis.terms) if i not in paired)))
        source = f"'{keys[0][1]}'"
        for (previous, _), (position, key) in pairwise(keys):
            source += f" <{position - previous}> '{key}'"
    else:
        source = "(" + " | ".join(f"'{match}'" for match in sorted(expansion.matches(value))) + ")"
    return sql_cast(source, TSQUERY)


def clue_lookup(word: str, expansion: TermExpansion) -> ColumnElement[bool]:
    """Estimate clue coverage from postings, counting a CJK run as one clue."""
    vector = SearchDocument.search_vector
    lookup: ColumnElement[bool] = vector.bool_op("@@")(clue_query(word, expansion))
    for change in expansion.boundaries:
        if word in change.words:
            lookup |= vector.bool_op("@@")(clue_query(" ".join(change.replacement), _EXACT, phrase=True))
    return lookup


def _contains(value: str, expansion: TermExpansion, field: str | None, *, phrase: bool = False) -> ColumnElement[bool]:
    analysis = analyze(value)
    query = clue_query(value, expansion, phrase=phrase)
    # Positions do not record where punctuation or a space separates two CJK runs.
    separated_runs = "  " in analysis.unit_sequence
    if field is not None:
        conditions: list[ColumnElement[bool]] = [SearchValue.term_vector.bool_op("@@")(query)]
        if separated_runs:
            conditions.append(func.strpos(SearchValue.unit_sequence, analysis.unit_sequence) > 0)
        return _values(field, *conditions).exists()
    lookup = SearchDocument.search_vector.bool_op("@@")(query)
    if not separated_runs:
        return lookup
    occurrence = (
        select(SearchValue.document_id)
        .where(
            SearchValue.document_id == SearchDocument.id,
            SearchValue.field_name.in_(DEFAULT_FIELD_REGISTRY.free_text_fields),
            func.strpos(SearchValue.unit_sequence, analysis.unit_sequence) > 0,
        )
        .correlate(SearchDocument)
        .exists()
    )
    names = restriction_names()
    tags = select(names.c.tag_id).where(func.strpos(names.c.unit_sequence, analysis.unit_sequence) > 0)
    shared = and_(
        SearchDocument.resource_kind == "record",
        _values("category_tag_id", SearchValue.numeric_value.in_(tags)).exists(),
    )
    return lookup & or_(occurrence, shared)


def rank_query(value: str, expansion: TermExpansion = _EXACT) -> ColumnElement[object] | None:
    """Match any constituent term, including alternate spellings when requested."""
    keys = {key for term in analyze(value).terms for key in expansion.matches(term)}
    for change in expansion.boundaries:
        keys.update(change.replacement)
    if not keys:
        return None
    return sql_cast(" | ".join(f"'{term}'" for term in sorted(keys)), TSQUERY)


def _values(storage: str, *conditions: ColumnElement[bool]) -> Select[int]:
    """Select the document's own values of a field, leaving out record holders' values."""
    return (
        select(SearchValue.document_id)
        .where(
            SearchValue.document_id == SearchDocument.id,
            SearchValue.holder_build_id.is_(None),
            SearchValue.field_name == storage,
            *conditions,
        )
        .correlate(SearchDocument)
    )


def restriction_names() -> Subquery:
    """The indexed spelling and aliases of each approved, official restriction."""
    tag = aliased(SearchDocument)
    content = aliased(SearchDocumentContent)
    name = aliased(SearchValue)
    return (
        select(
            sql_cast(content.document_data["tag_id"].astext, Numeric).label("tag_id"),
            name.text_value,
            name.normalized_text,
            name.unit_sequence,
            name.locale,
        )
        .select_from(tag)
        .join(content, content.document_id == tag.id)
        .join(name, name.document_id == tag.id)
        .where(
            tag.resource_kind == "metadata",
            content.document_data["authority"].astext == "official",
            content.document_data["semantic_kind"].astext == "restriction",
            name.field_name == "restriction",
        )
        .subquery()
    )


def _record_restriction(name: str | None = None) -> ColumnElement[bool]:
    names = restriction_names()
    tags = select(names.c.tag_id)
    if name is not None:
        tags = tags.where(names.c.normalized_text == name)
    return and_(
        SearchDocument.resource_kind == "record",
        _values("category_tag_id", SearchValue.numeric_value.in_(tags)).exists(),
    )


def matches_implying_tag(storage: str, name: str) -> ColumnElement[bool]:
    """Find builds with a tag that implies the one named `name`, by the tag's indexed names."""
    metadata = aliased(SearchDocument)
    roots = (
        select(TagDefinition.id)
        .join(metadata, metadata.source_key == func.concat("tag:", TagDefinition.id))
        .join(SearchValue, SearchValue.document_id == metadata.id)
        .where(
            metadata.resource_kind == "metadata",
            SearchValue.field_name == ("pattern" if storage == "type" else storage),
            SearchValue.normalized_text == name,
        )
    )
    if storage != "tag":
        roots = roots.where(TagDefinition.authority == "official")
    met = TagImplication.met_by(roots)
    return and_(
        SearchDocument.resource_kind == "build",
        SearchDocument.source_key.in_(
            select(sql_cast(TagAssignment.build_id, Text))
            .join(Build, Build.id == TagAssignment.build_id)
            .join(met, (met.c.tag_id == TagAssignment.tag_id) & (met.c.build_kind == Build.category))
            .where(
                met.c.tag_id != met.c.root_id,
                TagAssignment.definition.has(moderation_status="approved"),
            )
        ),
    )


def _comparison(
    column: ColumnElement[object],
    expression: FieldExpression,
    field_type: FieldType,
    compared: ScalarValue | RangeValue | None = None,
) -> ColumnElement[bool]:
    """Compare a column with the clause's value, or with `compared` when the stored value differs."""
    value = expression.value if compared is None else compared

    def test(operator: ComparisonOperator, bound: TypedValue) -> ColumnElement[bool]:
        # SQLAlchemy rejects ordering comparisons against a boolean even if we
        # only use the equality result.
        match operator:
            case ComparisonOperator.EQUAL:
                return column == bound
            case ComparisonOperator.LESS_THAN:
                return column < bound
            case ComparisonOperator.LESS_THAN_OR_EQUAL:
                return column <= bound
            case ComparisonOperator.GREATER_THAN:
                return column > bound
            case ComparisonOperator.GREATER_THAN_OR_EQUAL:
                return column >= bound

    return and_(*(test(*part) for part in typed_comparisons(expression.operator, value, field_type)))
