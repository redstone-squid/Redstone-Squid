"""Check suggestion limits, visibility, provider failures, and content revisions."""

from functools import partial

import anyio
import pytest

from squid.core.actors import AnonymousActor, UserActor
from squid.core.suggestions.application import (
    Candidate,
    SuggestionRegistry,
    SuggestionService,
    SuggestionSource,
)
from squid.core.suggestions.domain import (
    MAX_QUERY_SUGGESTIONS,
    SourceKind,
    SuggestionRequest,
    SuggestionResult,
    Visibility,
)
from squid.core.suggestions.infrastructure.providers import StaticProvider

NAMES = [f"restriction_{index:02d}" for index in range(40)]


class RecordingProvider:
    def __init__(self, candidates: tuple[Candidate, ...] = ()) -> None:
        self.candidates_returned = candidates
        self.requests: list[SuggestionRequest] = []

    async def candidates(self, request: SuggestionRequest) -> tuple[Candidate, ...]:
        self.requests.append(request)
        return self.candidates_returned


class FailingProvider:
    async def candidates(self, request: SuggestionRequest) -> tuple[Candidate, ...]:
        del request
        msg = "the database is on fire"
        raise RuntimeError(msg)


class HangingProvider:
    async def candidates(self, request: SuggestionRequest) -> tuple[Candidate, ...]:
        del request
        await anyio.sleep(30)
        return ()


class AllowingAuthorizer:
    def __init__(self, *, allowed: bool) -> None:
        self.allowed = allowed
        self.nodes: list[str] = []

    async def allows(self, node: str) -> bool:
        self.nodes.append(node)
        return self.allowed


def service_for(source: SuggestionSource, *, timeout_seconds: float = 2.0) -> partial[SuggestionService]:
    return partial(SuggestionService, SuggestionRegistry.of((source,)), timeout_seconds=timeout_seconds)


def gated_source(node: str = "build.submission.view_pending") -> SuggestionSource:
    return SuggestionSource(
        id="restrictions",
        provider=StaticProvider.of(NAMES),
        visibility=Visibility.REQUIRES_NODE,
        required_nodes=(node,),
    )


async def test_provider_failure_returns_empty_instead_of_raising() -> None:
    service = service_for(SuggestionSource(id="restrictions", provider=FailingProvider()))
    assert await service(actor=AnonymousActor()).suggest(SuggestionRequest(source="restrictions")) == SuggestionResult()


async def test_a_hanging_provider_is_bounded_and_returns_empty() -> None:
    service = service_for(SuggestionSource(id="restrictions", provider=HangingProvider()), timeout_seconds=0.05)
    with anyio.fail_after(5):
        result = await service(actor=AnonymousActor()).suggest(SuggestionRequest(source="restrictions"))
    assert result.items == ()


async def test_gated_source_is_refused_without_an_authorizer() -> None:
    source = gated_source()
    result = await service_for(source)(actor=AnonymousActor()).suggest(SuggestionRequest(source="restrictions"))
    assert result.items == ()


async def test_gated_source_is_served_when_the_authorizer_allows() -> None:
    source = gated_source()
    authorizer = AllowingAuthorizer(allowed=True)
    result = await service_for(source)(actor=AnonymousActor()).suggest(
        SuggestionRequest(source="restrictions"), authorizer=authorizer
    )
    assert len(result.items) == MAX_QUERY_SUGGESTIONS


async def test_viewer_scoped_source_is_refused_for_an_anonymous_caller() -> None:
    source = SuggestionSource(id="restrictions", provider=StaticProvider.of(NAMES), visibility=Visibility.VIEWER_SCOPED)
    service = service_for(source)
    assert (await service(actor=AnonymousActor()).suggest(SuggestionRequest(source="restrictions"))).items == ()
    signed_in = SuggestionRequest(source="restrictions", viewer=UserActor(account_id=7))
    assert (await service(actor=UserActor(account_id=7)).suggest(signed_in)).items


async def test_enumerate_returns_the_whole_set_unranked() -> None:
    source = SuggestionSource(id="restrictions", provider=StaticProvider.of(NAMES), kind=SourceKind.ENUMERABLE)
    result = await service_for(source)(actor=AnonymousActor()).enumerate("restrictions")
    assert [item.value for item in result.items] == NAMES


async def test_persistent_lookup_distinguishes_provider_failure_from_no_matches() -> None:
    service = service_for(SuggestionSource(id="restrictions", provider=FailingProvider()))
    with pytest.raises(RuntimeError, match="database is on fire"):
        await service(actor=AnonymousActor()).suggest(SuggestionRequest(source="restrictions"), raise_on_failure=True)
