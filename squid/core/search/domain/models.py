"""Search requests and results, built the same way by the bot and the API."""

from dataclasses import dataclass
from enum import StrEnum
from typing import Literal, Self

from squid.core.errors import ErrorCode, ValidationError
from squid.core.pagination import MAX_PAGE_OFFSET
from squid.core.search.domain.query import BuildQuery, RecordQuery
from squid.core.search.domain.scope import SearchScope as SearchScope
from squid.core.validation import (
    AboveMaximum,
    AboveMaximumParams,
    BelowMinimum,
    BelowMinimumParams,
    FieldErrorCode,
    SimpleIssue,
)


class SearchMode(StrEnum):
    """Candidate ranking strategy."""

    LEXICAL = "lexical"
    SEMANTIC = "semantic"


class SortDirection(StrEnum):
    """Direction for an explicit search-field sort."""

    ASCENDING = "asc"
    DESCENDING = "desc"


@dataclass(frozen=True, slots=True)
class SearchSort:
    """A field and direction used to sort search results."""

    field: str
    direction: SortDirection = SortDirection.ASCENDING

    @classmethod
    def parse(cls, value: str | None) -> SearchSort | None:
        """Parse `field` as ascending and `-field` as descending.

        None selects the default ordering. Empty field names raise ValidationError;
        whether a named field supports sorting is checked by SearchService.
        """
        if value is None:
            return None
        direction = SortDirection.DESCENDING if value.startswith("-") else SortDirection.ASCENDING
        field = value.removeprefix("-")
        if not field:
            msg = "sort field is required"
            raise ValidationError(
                msg,
                code=ErrorCode.INVALID_QUERY,
                issues=(SimpleIssue(field="/query/sort", code=FieldErrorCode.REQUIRED),),
            )
        return cls(field, direction)


@dataclass(frozen=True, slots=True)
class SearchResultAnchor:
    """Find the page containing a build or record by its indexed source ID."""

    resource_kind: Literal["build", "record"]
    source_id: str


@dataclass(frozen=True, slots=True)
class RecordReference:
    """A record, written `record:12`, or one that covers many sizes, `span:12`."""

    kind: Literal["record", "span"]
    id: int

    @classmethod
    def parse(cls, text: str) -> Self:
        kind, _, number = text.partition(":")
        if kind not in ("record", "span") or not number.isdecimal() or len(number) > 18:
            msg = "Name a record as record:12 or span:12."
            raise ValidationError(msg)
        return cls(kind, int(number))


type HistogramField = Literal["width", "opening_time"]


@dataclass(frozen=True, slots=True)
class SearchRange:
    field: HistogramField
    lower: int | None
    upper: int | None

    def __post_init__(self) -> None:
        if self.lower is not None and self.upper is not None and self.lower > self.upper:
            msg = f"{self.field} minimum exceeds maximum"
            raise ValidationError(msg, code=ErrorCode.INVALID_QUERY)


@dataclass(frozen=True, slots=True)
class SearchRequest:
    """Search text, filters, and paging options shared by the bot and API."""

    query: str
    scope: SearchScope = SearchScope.RECORDS
    mode: SearchMode = SearchMode.LEXICAL
    page_size: int = 5
    offset: int = 0
    sort: SearchSort | None = None
    visible_statuses: frozenset[str] | None = None
    group_by_build: bool = False
    lenient: bool = False
    """Read a query the grammar rejects as plain words instead of failing."""
    collapse_variants: bool = False
    """Show records that differ only in restrictions or release as one result, with the others in its
    `variants`. Only relevance order does this."""
    variants_of: RecordReference | None = None
    """Keep only this record and its variants."""
    parsed_query: BuildQuery | RecordQuery | None = None
    anchor: SearchResultAnchor | None = None
    ranges: tuple[SearchRange, ...] = ()
    include_record_index_health: bool = False
    include_counts: bool = False
    distributions: tuple[HistogramField, ...] = ()
    related_record_limit: int | None = None
    """Number of related records to hydrate per grouped build in build scope."""

    def __post_init__(self) -> None:
        if self.related_record_limit is not None and (
            self.related_record_limit < 1 or self.scope is not SearchScope.BUILDS or not self.group_by_build
        ):
            msg = "A related record limit requires grouped build search and must be positive."
            raise ValidationError(msg)
        if self.collapse_variants and self.group_by_build:
            msg = "Results grouped by build can't also collapse record variants."
            raise ValidationError(msg)
        if self.parsed_query is not None and self.parsed_query.scope is not self.scope:
            msg = "parsed query scope must match the search request"
            raise ValidationError(msg, code=ErrorCode.INVALID_QUERY)
        if not 1 <= self.page_size <= 50:
            msg = "page_size must be between 1 and 50"
            raise ValidationError(
                msg,
                issues=(
                    BelowMinimum(field="page_size", params=BelowMinimumParams(minimum=1))
                    if self.page_size < 1
                    else AboveMaximum(field="page_size", params=AboveMaximumParams(maximum=50)),
                ),
            )
        # The REST layer rejects out-of-range offsets as 422 before reaching here; this guards the
        # Discord bot and any other in-process caller.
        if not 0 <= self.offset <= MAX_PAGE_OFFSET:
            msg = f"offset must be between 0 and {MAX_PAGE_OFFSET}"
            raise ValidationError(
                msg,
                issues=(
                    BelowMinimum(field="offset", params=BelowMinimumParams(minimum=0))
                    if self.offset < 0
                    else AboveMaximum(field="offset", params=AboveMaximumParams(maximum=MAX_PAGE_OFFSET)),
                ),
            )


@dataclass(frozen=True, slots=True)
class SearchMatch:
    """A contributing document and its ranking branches, if relevance was used."""

    resource_kind: Literal["build", "record", "span", "metadata"]
    source_id: str
    branches: tuple[str, ...] = ()
