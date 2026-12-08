"""Search application extension points implemented by persistence adapters."""

from dataclasses import dataclass
from typing import Protocol

from squid.core.search.application.results import RecordSearchHit, SearchHit
from squid.core.search.domain import FieldDefinition, SearchQuery, SearchRequest


@dataclass(frozen=True, slots=True)
class SearchSlice:
    """A page of backend results and the total available for pagination.

    Ranked searches may limit the candidate pool, so total need not count every
    document that matches the filters.
    """

    hits: tuple[SearchHit, ...]
    total: int
    warnings: tuple[str, ...] = ()
    offset: int | None = None
    total_is_bounded: bool = False
    records_indexing: bool = False


class SearchBackend(Protocol):
    """Persistence operations required by the search application service."""

    async def search(
        self,
        request: SearchRequest,
        query: SearchQuery,
        *,
        sort_field: FieldDefinition | None = None,
        query_embedding: QueryEmbedding | None = None,
    ) -> SearchSlice:
        """Return the page containing the anchor, or the page at `request.offset`.

        `query` and `sort_field` are `request.query` and `request.sort` after the
        service has parsed and resolved them against the field registry.
        """
        ...

    async def build_records(
        self, build_key: str, request: SearchRequest, query: SearchQuery
    ) -> tuple[RecordSearchHit, ...]:
        """Expand one build-scope group's records using the listing's query and visibility."""
        ...

    async def histogram(self, request: SearchRequest, query: SearchQuery, field: str) -> list[tuple[int, int, int]]:
        """Return occupied half-open bins with distinct document counts."""
        ...

    async def count(self, request: SearchRequest, query: SearchQuery) -> int:
        """Count every document `query` matches in `request.scope`, without ranking limits or grouping."""
        ...

    async def suggest(self, query: SearchQuery, *, limit: int) -> tuple[str, ...]: ...


@dataclass(frozen=True, slots=True)
class QueryEmbedding:
    """A query vector and the model used to generate it."""

    vector: list[float]
    model: str
