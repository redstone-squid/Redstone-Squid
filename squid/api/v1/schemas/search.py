"""Public search metadata and result representations."""

from collections.abc import Mapping
from decimal import Decimal
from typing import Annotated, Literal, TypedDict

from pydantic import BaseModel, ConfigDict, Field

from squid.api.pagination import PageAnchor
from squid.core.builds.application.queries import PublicBuildSummary
from squid.core.catalogue.domain.baseline import BaselineRestriction
from squid.core.catalogue.domain.titles import CatalogueName
from squid.core.records.application.metrics import RecordHolderSummary, RecordMetric
from squid.core.records.application.read_models import VolumeRange
from squid.core.records.domain import RecordCriterion
from squid.core.records.domain.models import RecordRelease
from squid.core.records.domain.regions.openings import DoorWinningRegion
from squid.core.records.domain.regions.spans import OpeningSpan
from squid.core.search.application.results import MetadataSearchHit, MultiSizeSearchHit, RecordSearchHit, RecordVariant
from squid.core.search.domain import (
    BooleanExpression,
    BooleanOperator,
    ComparisonOperator,
    FieldDefinition,
    FieldExpression,
    FieldGroup,
    FieldMatch,
    FieldType,
    NotExpression,
    PresenceExpression,
    QueryClause,
    RangeValue,
    SearchMatch,
    SearchScope,
    TextExpression,
)
from squid.core.search.domain.query import QueryExpression, ScalarValue
from squid.core.versions.domain import Edition


class SearchFieldChoice(BaseModel):
    """An accepted value of an enumerated field."""

    model_config = ConfigDict(extra="forbid")

    value: str
    scopes: list[SearchScope] = Field(description="Catalogue tabs that accept this value.")


class SearchField(BaseModel):
    """A field queries can filter or sort on.

    The response is the same in every language. Clients label built-in fields and
    their choices from the vocabulary contract: names from `search_field`,
    descriptions from `search_field_description`, and choices from the group in
    `vocabulary`.
    """

    model_config = ConfigDict(extra="forbid")

    name: str
    aliases: list[str]
    type: FieldType
    label: str | None = Field(description="The data tag's name for a tag field; null for built-in fields.")
    group: FieldGroup
    unit: str | None = Field(description="The unit of a number written without a suffix, such as `gt`.")
    scopes: list[SearchScope] = Field(
        description="Catalogue tabs that can use the field. The all and metadata scopes accept every field."
    )
    multi_valued: bool
    supports_range: bool
    supports_sort: bool
    metric: bool = Field(description="A holder measurement that the records table shows as a column.")
    choices: list[SearchFieldChoice] | None = Field(description="Every accepted value, or null for free-form fields.")
    vocabulary: str | None = Field(description="The vocabulary group that labels `choices`.")
    examples: list[str] = Field(description="Complete queries that use the field.")

    @classmethod
    def from_domain(cls, field: FieldDefinition) -> SearchField:
        choices = field.value_choices()
        return cls(
            name=field.name,
            aliases=list(field.aliases),
            type=field.value_type,
            # Tag names are user data, so they are the same in every language.
            label=field.label.resolve() if field.label is not None else None,
            group=field.group,
            unit=field.unit,
            scopes=sorted(field.scopes),
            multi_valued=field.multi_valued,
            supports_range=field.supports_range,
            supports_sort=field.supports_sort,
            metric=field.holder_scoped,
            choices=None
            if choices is None
            else [SearchFieldChoice(value=choice.value, scopes=sorted(choice.scopes)) for choice in choices],
            vocabulary=field.vocabulary,
            examples=list(field.examples),
        )


class SearchSuggestions(BaseModel):
    """Indexed terms completing a partial query."""

    model_config = ConfigDict(extra="forbid")

    suggestions: list[str]


class RecordVariantEntry(BaseModel):
    """Another matching record that differs from its result only in restrictions or release."""

    model_config = ConfigDict(extra="forbid")

    record_id: int
    catalogue_name: CatalogueName
    release: RecordRelease | None

    @classmethod
    def from_domain(cls, variant: RecordVariant) -> RecordVariantEntry:
        return cls(record_id=variant.record_id, catalogue_name=variant.catalogue_name, release=variant.release)


class RecordSearchEntry(BaseModel):
    """Record facts copied from the search index, with current holder summaries.

    Everything except `holders` reflects the last projection update and may lag
    behind current data.
    """

    model_config = ConfigDict(extra="forbid")

    record_id: int
    catalogue_name: CatalogueName
    build_id: int
    criterion: RecordCriterion
    edition: Edition
    release: RecordRelease | None = None
    """The release the record is read at, or null for all-time."""
    metrics: dict[str, RecordMetric]
    """The measurements of `build_id`'s holder."""
    holder_build_ids: list[int] = Field(default_factory=list)
    holders: list[RecordHolderSummary] = Field(default_factory=list)
    matched: bool = True
    retired: bool = False
    evidence: list[FieldMatch] = Field(default_factory=list)
    """Values that made the record match, with character ranges to highlight."""
    variants: list[RecordVariantEntry] = Field(default_factory=list)
    """The first few other matches of its family. Set only with `collapse_variants`."""
    more_variants: bool = False
    """Whether `variants_of` would list more."""

    @classmethod
    def from_domain(cls, hit: RecordSearchHit) -> RecordSearchEntry:
        return cls(
            record_id=hit.record_id,
            catalogue_name=hit.catalogue_name,
            build_id=hit.build_id,
            criterion=hit.criterion,
            edition=hit.edition,
            release=hit.release,
            metrics=dict(hit.metrics),
            holder_build_ids=list(hit.holder_build_ids),
            holders=list(hit.holders),
            matched=hit.matched,
            retired=hit.retired,
            evidence=list(hit.evidence.matches),
            variants=[RecordVariantEntry.from_domain(variant) for variant in hit.variants],
            more_variants=hit.more_variants,
        )


class MultiSizeSearchRange(BaseModel):
    """Sizes a door wins, and its volume there, or at the searched size alone."""

    model_config = ConfigDict(extra="forbid")

    region: DoorWinningRegion
    holders: list[RecordHolderSummary]
    volume: VolumeRange | None


class MultiSizeSearchEntry(BaseModel):
    """A door record that covers many sizes, such as every 3 high door.

    `ranges` lists the first few ranges of sizes, or those a searched creator wins. A search for
    one size sets `opening` and lists only the range with that size, or none when nobody wins it.
    """

    model_config = ConfigDict(extra="forbid")

    record_id: int
    catalogue_name: CatalogueName
    edition: Edition
    release: RecordRelease | None
    span: OpeningSpan
    opening: tuple[int, int, int] | None
    ranges: list[MultiSizeSearchRange]
    remaining_ranges: int
    evidence: list[FieldMatch] = Field(default_factory=list)
    """Values that made the record match, with character ranges to highlight."""
    variants: list[RecordVariantEntry] = Field(default_factory=list)
    """The first few other matches of its family. Set only with `collapse_variants`."""
    more_variants: bool = False
    """Whether `variants_of` would list more."""

    @classmethod
    def from_domain(cls, hit: MultiSizeSearchHit) -> MultiSizeSearchEntry:
        return cls(
            record_id=hit.record_id,
            catalogue_name=hit.catalogue_name,
            edition=hit.edition,
            release=hit.release,
            span=hit.span,
            opening=hit.opening,
            ranges=[
                MultiSizeSearchRange(region=found.region, holders=list(found.holders), volume=found.volume)
                for found in hit.ranges
            ],
            remaining_ranges=hit.remaining_ranges,
            evidence=list(hit.evidence.matches),
            variants=[RecordVariantEntry.from_domain(variant) for variant in hit.variants],
            more_variants=hit.more_variants,
        )


class MetadataSearchEntry(BaseModel):
    """A matched tag or version entry."""

    model_config = ConfigDict(extra="forbid")

    id: str
    title: str
    metadata_kind: str
    slug: str | None
    description: str | None
    aliases: list[str]

    @classmethod
    def from_domain(cls, hit: MetadataSearchHit) -> MetadataSearchEntry:
        return cls(
            id=hit.source_id,
            title=hit.title,
            metadata_kind=hit.metadata_kind,
            slug=hit.slug,
            description=hit.description,
            aliases=list(hit.aliases),
        )


class BuildSearchResult(BaseModel):
    """A build match, hydrated from the authoritative record."""

    model_config = ConfigDict(extra="forbid")

    resource_kind: Literal["build"] = "build"
    score: float | None
    build: PublicBuildSummary
    grouped: bool = False
    records: list[RecordSearchEntry] = Field(default_factory=list)
    matches: list[SearchMatch] = Field(default_factory=list)
    evidence: list[FieldMatch] = Field(default_factory=list)
    """Values of this document that matched, with character ranges to highlight."""


class RecordSearchResult(BaseModel):
    """A computed record match."""

    model_config = ConfigDict(extra="forbid")

    resource_kind: Literal["record"] = "record"
    score: float | None
    record: RecordSearchEntry


class MultiSizeSearchResult(BaseModel):
    """A match among door records that cover many sizes."""

    model_config = ConfigDict(extra="forbid")

    resource_kind: Literal["span"] = "span"
    score: float | None
    span: MultiSizeSearchEntry


class MetadataSearchResult(BaseModel):
    """A tag or version match."""

    model_config = ConfigDict(extra="forbid")

    resource_kind: Literal["metadata"] = "metadata"
    score: float | None
    metadata: MetadataSearchEntry
    matches: list[SearchMatch] = Field(default_factory=list)
    evidence: list[FieldMatch] = Field(default_factory=list)
    """Values of this document that matched, with character ranges to highlight."""


type SearchResult = Annotated[
    BuildSearchResult | RecordSearchResult | MultiSizeSearchResult | MetadataSearchResult,
    Field(discriminator="resource_kind"),
]

type SearchFilterValue = str | int | float | bool


class SearchFilterRange(BaseModel):
    """The inclusive bounds of a range clause such as `width:[2 TO 4]`."""

    model_config = ConfigDict(extra="forbid")

    lower: SearchFilterValue
    upper: SearchFilterValue


class SearchPredicate(BaseModel):
    """A typed search predicate."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal["text", "field", "presence"]
    field: str | None = Field(description="The canonical field name, or null for bare text.")
    operator: ComparisonOperator | None
    value: SearchFilterValue | SearchFilterRange | None = Field(
        description="The coerced value: numbers in the field's unit, timestamps as ISO 8601, and a date alone for "
        "that whole UTC day. Null for presence."
    )
    is_set: bool | None = Field(description="For presence clauses, whether the field must have a value.")

    @classmethod
    def from_leaf(cls, expression: QueryExpression) -> SearchPredicate:
        match expression:
            case TextExpression(value=value):
                return cls(kind="text", field=None, operator=None, value=value, is_set=None)
            case PresenceExpression(field=field, is_set=is_set):
                return cls(kind="presence", field=field.name, operator=None, value=None, is_set=is_set)
            case FieldExpression(field=field, operator=operator, value=RangeValue(lower=lower, upper=upper)):
                bounds = SearchFilterRange(lower=_filter_value(lower), upper=_filter_value(upper))
                return cls(kind="field", field=field.name, operator=operator, value=bounds, is_set=None)
            case FieldExpression(field=field, operator=operator, value=value):
                assert not isinstance(value, RangeValue)
                return cls(kind="field", field=field.name, operator=operator, value=_filter_value(value), is_set=None)
            case _:
                msg = "Query leaves are text, field or presence clauses."
                raise AssertionError(msg)


class SearchFilter(SearchPredicate):
    negated: bool
    text: str = Field(description="The clause in query syntax.")
    without: str = Field(description="The normalized query with this clause removed.")

    @classmethod
    def from_domain(cls, clause: QueryClause) -> SearchFilter:
        expression = clause.expression
        negated = isinstance(expression, NotExpression)
        if isinstance(expression, NotExpression):
            expression = expression.operand
        return cls(
            **SearchPredicate.from_leaf(expression).model_dump(),
            negated=negated,
            text=clause.text,
            without=clause.without,
        )


class SearchGroup(BaseModel):
    kind: BooleanOperator
    children: list[SearchPredicate | SearchGroup | SearchNegation]


class SearchNegation(BaseModel):
    kind: Literal["not"]
    child: SearchPredicate | SearchGroup | SearchNegation


SearchGroup.model_rebuild()


type SearchNode = SearchPredicate | SearchGroup | SearchNegation


def search_node(expression: QueryExpression) -> SearchNode:
    if isinstance(expression, BooleanExpression):
        return SearchGroup(kind=expression.operator, children=[search_node(item) for item in expression.operands])
    if isinstance(expression, NotExpression):
        return SearchNegation(kind="not", child=search_node(expression.operand))
    return SearchPredicate.from_leaf(expression)


def _filter_value(value: ScalarValue) -> SearchFilterValue:
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    return value


class SearchCounts(BaseModel):
    """Matches in each scope tab; null where the query cannot run in that scope."""

    model_config = ConfigDict(extra="forbid")

    all: int | None
    builds: int | None
    records: int | None
    metadata: int | None

    @classmethod
    def from_domain(cls, counts: Mapping[SearchScope, int | None]) -> SearchCounts:
        return cls(**{scope.value: counts.get(scope) for scope in SearchScope})


SearchHistogramBin = TypedDict("SearchHistogramBin", {"from": int, "to": int, "count": int})


class SearchHistogram(BaseModel):
    kind: Literal["histogram"] = "histogram"
    bins: list[SearchHistogramBin]


class SearchResultPage(BaseModel):
    """One page of ranked search results with the parsed query's filters."""

    model_config = ConfigDict(extra="forbid")

    title_baseline: BaselineRestriction | None = None
    items: list[SearchResult]
    total: int
    total_is_bounded: bool = Field(
        description="`total` is a lower bound: ranking limited the candidates or counting stopped early."
    )
    next: PageAnchor | None
    prev: PageAnchor | None
    normalized_query: str
    expression: SearchNode | None
    filters: list[SearchFilter]
    distributions: dict[str, SearchHistogram] | None = None
    counts: SearchCounts | None = Field(
        description="Present when requested with `counts=true`. Counts ignore grouping and ranking limits."
    )
