"""Cross-resource search and suggestion route tests."""

from collections.abc import Sequence
from dataclasses import replace
from typing import NamedTuple, override

import pytest

from squid.api.security import ANONYMOUS
from squid.api.v1.schemas.search import BuildSearchResult, MetadataSearchResult, RecordSearchResult, SearchCounts
from squid.api.v1.search import build_hit_id, search, suggest_terms
from squid.core.actors import current_acting_context
from squid.core.builds.application import BuildQueryService
from squid.core.builds.application.queries import PublicBuildSummary
from squid.core.builds.domain import BuildStatus
from squid.core.builds.models import Build, Door
from squid.core.errors import DataIntegrityError
from squid.core.pagination import PageAnchor
from squid.core.records.application.metrics import MetricUnit, RecordMetric
from squid.core.records.domain import RecordCriterion
from squid.core.search.application import SearchQueryParser, SearchService
from squid.core.search.application.fields import FieldRegistry
from squid.core.search.application.results import BuildSearchHit, MetadataSearchHit, RecordSearchHit, SearchPage
from squid.core.search.domain import FieldMatch, SearchEvidence, SearchMatch, SearchQuery, SearchRequest, SearchScope
from tests.support.catalogue import catalogue_name


class Fakes(NamedTuple):
    """Search and build-query service subclasses driven by route tests."""

    search: SearchRecorder
    build_queries: BuildQueryFake


class SearchRecorder(SearchService):
    def __init__(self, page: SearchPage) -> None:
        self.page = page
        self.requests: list[SearchRequest] = []
        self.suggestions: list[tuple[str, int]] = []

    @override
    async def search(self, request: SearchRequest, *, registry: FieldRegistry | None = None) -> SearchPage:
        self.requests.append(request)
        if request.include_counts:
            return replace(
                self.page,
                counts={SearchScope.ALL: 7, SearchScope.BUILDS: 4, SearchScope.RECORDS: None, SearchScope.METADATA: 3},
            )
        return self.page

    @override
    async def suggest(self, query: str | SearchQuery, *, limit: int = 5) -> tuple[str, ...]:
        self.suggestions.append((str(query), limit))
        return ("piston",)


class BuildQueryFake(BuildQueryService):
    def __init__(self, builds: list[Build]) -> None:
        self.builds = builds
        self.requested: list[tuple[int, ...]] = []

    @override
    async def get_public_summaries(
        self, build_ids: Sequence[int], *, include_record_counts: bool = True
    ) -> Sequence[PublicBuildSummary]:
        self.requested.append(tuple(build_ids))
        return [PublicBuildSummary.from_build(b) for b in self.builds if b.submission_status is BuildStatus.APPROVED]


def indexed_build(build_id: int = 42) -> Build:
    return Door(
        id=build_id,
        submitter_account_id=123,
        submission_status=BuildStatus.APPROVED,
        versions=["1.21"],
        door_width=2,
        door_height=2,
        patterns=["Regular"],
        orientation="Door",
    )


def fakes(page: SearchPage, builds: list[Build] | None = None) -> Fakes:
    return Fakes(SearchRecorder(page), BuildQueryFake(builds or []))


def empty_page() -> SearchPage:
    return SearchPage(hits=(), total=0, next=None, prev=None)


@pytest.mark.asyncio
async def test_search_renders_each_resource_kind_and_hydrates_builds() -> None:
    page = SearchPage(
        hits=(
            BuildSearchHit(
                source_id="42", catalogue_name=catalogue_name("Stale projection title"), status="approved", score=1.5
            ),
            RecordSearchHit(
                source_id="record:7",
                catalogue_name=catalogue_name("Smallest 2x2", "all-time"),
                build_id=42,
                build_title="A door",
                criterion=RecordCriterion.SMALLEST,
                score=1.0,
                metrics={"volume": RecordMetric.render(30, MetricUnit.BLOCKS)},
            ),
            MetadataSearchHit(source_id="tag:3", title="Seamless", metadata_kind="tag", score=0.5),
        ),
        total=9,
        next=PageAnchor(offset=3),
        prev=None,
    )
    graph = fakes(page, [indexed_build()])

    result = await search.fn(ANONYMOUS, graph.search, graph.build_queries, q="piston", search_scope=SearchScope.ALL)

    assert [item.resource_kind for item in result.items] == ["build", "record", "metadata"]
    build_item, record_item, metadata_item = result.items
    assert isinstance(build_item, BuildSearchResult)
    assert isinstance(record_item, RecordSearchResult)
    assert isinstance(metadata_item, MetadataSearchResult)
    # The authoritative row wins over the projection snapshot's copy of the same facts.
    assert build_item.build.catalogue_name.formal.first_line != "Stale projection title"
    assert build_item.build.id == 42
    assert record_item.record.record_id == 7
    assert metadata_item.metadata.id == "tag:3"
    assert result.total == 9
    assert result.next is not None
    assert result.next.offset == 3


async def test_grouped_api_returns_record_context_and_origin() -> None:
    record = RecordSearchHit(
        "record:7",
        catalogue_name("Smallest door"),
        42,
        "Seamless door",
        RecordCriterion.SMALLEST,
        holder_build_ids=(42, 57),
        evidence=SearchEvidence((FieldMatch("title", "Smallest door", ((9, 13),)),)),
    )
    hit = BuildSearchHit(
        "42",
        catalogue_name("Stale title"),
        "approved",
        records=(record,),
        matches=(SearchMatch("record", "record:7", ("full_text",)),),
        evidence=SearchEvidence((FieldMatch("title", "Stale title", ((0, 5),)),)),
    )
    graph = fakes(SearchPage((hit,), total=1, next=None, prev=None), [indexed_build()])

    result = await search.fn(ANONYMOUS, graph.search, graph.build_queries, q="door", group_by_build=True)

    assert graph.search.requests[0].group_by_build
    item = result.items[0]
    assert isinstance(item, BuildSearchResult)
    assert item.grouped
    assert item.records[0].holder_build_ids == [42, 57]
    assert item.records[0].evidence == list(record.evidence.matches)
    assert item.matches == list(hit.matches)
    assert item.evidence == list(hit.evidence.matches)
    assert item.model_dump(mode="json")["matches"][0]["branches"] == ["full_text"]


@pytest.mark.asyncio
async def test_search_never_widens_build_visibility_past_confirmed() -> None:
    graph = fakes(empty_page())

    await search.fn(
        ANONYMOUS,
        graph.search,
        graph.build_queries,
        q="status:pending",
        search_scope=SearchScope.ALL,
    )

    request = graph.search.requests[0]
    assert request.visible_statuses == frozenset({"approved"})


@pytest.mark.asyncio
async def test_search_drops_hits_whose_build_has_vanished() -> None:
    page = SearchPage(
        hits=(BuildSearchHit(source_id="42", catalogue_name=catalogue_name("Gone"), status="approved"),),
        total=1,
        next=None,
        prev=None,
    )
    graph = fakes(page)

    result = await search.fn(
        ANONYMOUS,
        graph.search,
        graph.build_queries,
        q="piston",
        search_scope=SearchScope.BUILDS,
    )

    assert result.items == []


@pytest.mark.asyncio
async def test_suggest_passes_the_caller_limit_through() -> None:
    graph = fakes(empty_page())

    with current_acting_context.set(ANONYMOUS.context()):
        result = await suggest_terms.fn(graph.search, q="pist", limit=3)

    assert result.suggestions == ["piston"]
    assert graph.search.suggestions == [("pist", 3)]


def test_an_unparsable_projection_key_is_a_server_fault_not_a_bad_request() -> None:
    """Malformed IDs originate in the search index, so the error must not blame the caller's query."""
    with pytest.raises(DataIntegrityError) as raised:
        build_hit_id("b1")

    assert raised.value.context == {"source_id": "b1"}


async def test_search_lists_filters_and_counts_scopes_only_on_request() -> None:
    parser = SearchQueryParser(scope=SearchScope.BUILDS)
    clauses = parser.clauses(parser.parse('width:[2 TO 4] NOT restriction:"no slime" door_width IS SET piston'))
    graph = fakes(SearchPage(hits=(), total=0, next=None, prev=None, clauses=clauses))

    uncounted = await search.fn(ANONYMOUS, graph.search, graph.build_queries, q="ignored")
    counted = await search.fn(ANONYMOUS, graph.search, graph.build_queries, q="ignored", counts=True)

    assert uncounted.counts is None
    assert counted.counts == SearchCounts(all=7, builds=4, records=None, metadata=3)
    assert [item.model_dump(exclude={"without"}) for item in uncounted.filters] == [
        {
            "kind": "field",
            "field": "width",
            "operator": "eq",
            "value": {"lower": 2, "upper": 4},
            "is_set": None,
            "negated": False,
            "text": "width:[2 TO 4]",
        },
        {
            "kind": "field",
            "field": "restriction",
            "operator": "eq",
            "value": "no slime",
            "is_set": None,
            "negated": True,
            "text": 'NOT restriction:"no slime"',
        },
        {
            "kind": "presence",
            "field": "door_width",
            "operator": None,
            "value": None,
            "is_set": True,
            "negated": False,
            "text": "door_width IS SET",
        },
        {
            "kind": "text",
            "field": None,
            "operator": None,
            "value": "piston",
            "is_set": None,
            "negated": False,
            "text": "piston",
        },
    ]
    assert uncounted.filters[0].without == 'NOT restriction:"no slime" AND door_width IS SET AND piston'


async def test_value_lists_preserve_negation_and_removal_in_response() -> None:
    parser = SearchQueryParser(scope=SearchScope.BUILDS)
    query = parser.parse("width<=5 NOT tag:any(slim,seamless)")
    graph = fakes(SearchPage(hits=(), total=0, next=None, prev=None, query=query, clauses=parser.clauses(query)))
    result = await search.fn(ANONYMOUS, graph.search, graph.build_queries, q=query.normalized)
    assert result.normalized_query == "width<=5 AND NOT (tag:slim OR tag:seamless)"
    tree = result.model_dump()["expression"]
    assert tree["kind"] == "and"
    negated = tree["children"][1]
    assert negated["kind"] == "not"
    assert negated["child"]["kind"] == "or"
    assert [leaf["value"] for leaf in negated["child"]["children"]] == ["slim", "seamless"]
    assert result.filters[1].without == "width<=5 AND NOT tag:seamless"
