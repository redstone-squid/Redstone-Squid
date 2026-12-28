"""Search application service tests."""

from collections.abc import Collection
from functools import partial
from types import TracebackType
from typing import Self, override
from unittest.mock import create_autospec

import pytest

from squid.core.errors import ValidationError
from squid.core.pagination import PageAnchor
from squid.core.records.application.ports import RecordCandidateRepository
from squid.core.search.application import SearchQueryParser, SearchService, SearchSlice
from squid.core.search.application.fields import DEFAULT_FIELD_REGISTRY, FieldRegistry
from squid.core.search.application.ports import QueryEmbedding
from squid.core.search.application.results import BuildSearchHit
from squid.core.search.domain import (
    BuildQuery,
    FieldDefinition,
    SearchMode,
    SearchQuery,
    SearchRequest,
    SearchScope,
)
from tests.support.catalogue import catalogue_name
from tests.support.public_builds import NoPublicBuilds
from tests.support.unit_of_work import CommittedState, FakeUnitOfWork


class FakeSearchBackend:
    """Return one fixed hit with a configurable total while recording calls inside a UoW scope."""

    def __init__(self, total: int = 25) -> None:
        self.calls: list[tuple[SearchRequest, SearchQuery, FieldDefinition | None]] = []
        self.suggestions: tuple[str, ...] = ("door",)
        self.total = total
        self.active_scopes = 0
        self.embeddings: list[QueryEmbedding | None] = []

    async def search(
        self,
        request: SearchRequest,
        query: SearchQuery,
        *,
        sort_field: FieldDefinition | None = None,
        query_embedding: QueryEmbedding | None = None,
    ) -> SearchSlice:
        assert self.active_scopes == 1
        self.calls.append((request, query, sort_field))
        self.embeddings.append(query_embedding)
        hit = BuildSearchHit("1", catalogue_name("Door"), "approved", score=0.5)
        return SearchSlice((hit,), self.total, warnings=("degraded",))

    async def histogram(self, request: SearchRequest, query: SearchQuery, field: str) -> list[tuple[int, int, int]]:
        self.calls.append((request, query, None))
        return [(1, 2, 3)]

    async def counts(
        self, request: SearchRequest, query: SearchQuery, scopes: Collection[SearchScope]
    ) -> dict[SearchScope, int]:
        assert self.active_scopes == 1
        return {scope: len(scope.value) for scope in scopes}

    async def suggest(self, query: SearchQuery, *, limit: int) -> tuple[str, ...]:
        return self.suggestions[:limit]


async def test_service_parses_query_and_reports_the_backend_total() -> None:
    backend = FakeSearchBackend()
    service = SearchService(uow_factory=partial(SearchUnitOfWork, backend), builds=NoPublicBuilds())

    page = await service.search(SearchRequest("status:approved door", scope=SearchScope.BUILDS, page_size=5))

    assert page.hits[0].resource_kind == "build"
    assert page.total == 25
    assert page.warnings == ("degraded",)
    assert backend.calls[0][1].normalized == "status:approved AND door"
    assert backend.calls[0][2] is None


async def test_service_uses_the_scoped_tree_without_reparsing_display_text() -> None:
    backend = FakeSearchBackend()
    service = SearchService(uow_factory=partial(SearchUnitOfWork, backend), builds=NoPublicBuilds())
    parsed = SearchQueryParser(scope=SearchScope.BUILDS).parse("door width:5")
    assert isinstance(parsed, BuildQuery)

    await service.search(SearchRequest("as typed", scope=SearchScope.BUILDS, parsed_query=parsed))

    assert backend.calls[0][1] is parsed
    with pytest.raises(ValidationError, match="scope"):
        SearchRequest("as typed", scope=SearchScope.RECORDS, parsed_query=parsed)


async def test_service_addresses_neighbouring_pages_by_offset() -> None:
    service = SearchService(uow_factory=partial(SearchUnitOfWork, FakeSearchBackend()), builds=NoPublicBuilds())

    page = await service.search(SearchRequest("door", page_size=5, offset=10))

    assert (page.prev, page.next) == (PageAnchor(offset=5), PageAnchor(offset=15))


class StaticFields:
    async def registry(self) -> FieldRegistry:
        return DEFAULT_FIELD_REGISTRY


class SearchUnitOfWork(FakeUnitOfWork[FakeSearchBackend]):
    """Track scope entry on the shared backend; reads stay observable without a commit."""

    def __init__(self, backend: FakeSearchBackend) -> None:
        super().__init__(CommittedState(backend, clone=lambda value: value))

    @override
    async def __aenter__(self) -> Self:
        self.state.active_scopes += 1
        return self

    @override
    async def __aexit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None, traceback: TracebackType | None
    ) -> None:
        self.state.active_scopes -= 1

    @property
    def search(self) -> FakeSearchBackend:
        return self.state

    @property
    def record_candidates(self) -> RecordCandidateRepository:
        return create_autospec(RecordCandidateRepository)

    @property
    def search_fields(self) -> StaticFields:
        return StaticFields()

    @override
    async def commit(self) -> None:
        raise AssertionError("Search must not commit.")


class FakeEmbeddingModel:
    model_name = "test-model"

    def __init__(self, backend: FakeSearchBackend, *, unavailable: bool = False, error: bool = False) -> None:
        self.backend = backend
        self.unavailable = unavailable
        self.error = error
        self.inputs: list[str] = []

    async def embed(self, text: str) -> list[float] | None:
        assert self.backend.active_scopes == 0, "Embedding requests must run outside database scopes."
        self.inputs.append(text)
        if self.error:
            raise RuntimeError("Embedding provider unavailable")
        return None if self.unavailable else [1.0, 0.0]


async def test_query_embedding_is_generated_outside_scopes_and_passed_to_search() -> None:
    backend = FakeSearchBackend()
    model = FakeEmbeddingModel(backend)
    service = SearchService(
        uow_factory=partial(SearchUnitOfWork, backend), builds=NoPublicBuilds(), embedding_model=model
    )

    await service.search(SearchRequest("door", mode=SearchMode.SEMANTIC))

    assert model.inputs == ["door"]
    assert backend.embeddings == [QueryEmbedding([1.0, 0.0], "test-model")]
    assert backend.active_scopes == 0


@pytest.mark.parametrize("raises", [False, True])
async def test_missing_or_failed_embedding_still_runs_the_result_query(raises: bool) -> None:
    backend = FakeSearchBackend()
    model = FakeEmbeddingModel(backend, unavailable=True, error=raises)
    service = SearchService(
        uow_factory=partial(SearchUnitOfWork, backend), builds=NoPublicBuilds(), embedding_model=model
    )

    page = await service.search(SearchRequest("door", mode=SearchMode.SEMANTIC))

    assert page.hits
    assert backend.embeddings == [None]
    assert backend.active_scopes == 0


async def test_service_counts_each_scope_and_skips_scopes_that_cannot_run_the_query() -> None:
    service = SearchService(uow_factory=partial(SearchUnitOfWork, FakeSearchBackend()), builds=NoPublicBuilds())

    page = await service.search(SearchRequest("criterion:fastest", include_counts=True))

    assert page.counts == {
        SearchScope.RECORDS: page.total,
        SearchScope.BUILDS: None,
        SearchScope.METADATA: len("metadata"),
        SearchScope.ALL: len("all"),
    }
