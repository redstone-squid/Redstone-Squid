"""Discord member lookups, caching, and the gateway-less client's login and shutdown.

Script discord.py HTTP responses to check how interactive lookups and background
weight refreshes distinguish absent members from unavailable membership information.
"""

import asyncio
from typing import Any, cast
from unittest.mock import AsyncMock

import aiohttp
import anyio
import pytest
from aiohttp import ClientResponse
from discord.errors import DiscordServerError, Forbidden, HTTPException, NotFound, RateLimited
from discord.http import HTTPClient, Route

from squid.core.permissions.errors import DiscordMemberServiceUnavailableError
from squid.core.permissions.infrastructure.discord_members import (
    DiscordRestGuildMembers,
)
from squid.discord_rest import RestOnlyClient, rebased_url, rest_client


class StubResponse:
    """The subset of `aiohttp.ClientResponse` discord.py's errors read."""

    def __init__(self, status: int) -> None:
        self.status = status
        self.reason = "stubbed"


def discord_error(kind: type[HTTPException], status: int, code: int = 0) -> HTTPException:
    return kind(cast(ClientResponse, StubResponse(status)), {"code": code, "message": "stubbed"})


class StubHTTPClient:
    """Replay scripted lookup results, repeating the last result after earlier ones are consumed."""

    def __init__(self, *results: Any) -> None:
        self._results = list(results)
        self.calls: list[tuple[int, int]] = []
        self.closes = 0

    async def get_member(self, guild_id: int, member_id: int) -> Any:
        self.calls.append((guild_id, member_id))
        result = self._results.pop(0) if len(self._results) > 1 else self._results[0]
        if isinstance(result, BaseException):
            raise result
        return result

    async def close(self) -> None:
        self.closes += 1


class FakeDiscordIds:
    """Maps every account to `account_id * 7`, so the two ids stay distinguishable."""

    def __init__(self, *, known: bool = True) -> None:
        self._known = known

    async def discord_id_for(self, account_id: int) -> int | None:
        return account_id * 7 if self._known else None


def resolver_for(http: StubHTTPClient, **kwargs: Any) -> DiscordRestGuildMembers:
    kwargs.setdefault("discord_ids", FakeDiscordIds())
    return DiscordRestGuildMembers(RestOnlyClient(cast(HTTPClient, http)), **kwargs)


async def test_member_reads_the_payload_role_ids() -> None:
    http = StubHTTPClient({"roles": ["11", "22"]})
    resolver = resolver_for(http)

    actor = await resolver.actor(1, 10)

    assert actor is not None
    assert actor.account_id == 1
    assert actor.discord_user_id == 7
    assert actor.guild_id == 10
    assert actor.discord_role_ids == frozenset({11, 22})
    assert http.calls == [(10, 7)]


async def test_an_account_without_a_discord_identity_is_not_a_member() -> None:
    """Not an error: a non-Discord account has no guild membership and so no role weight."""
    http = StubHTTPClient({"roles": ["11"]})
    resolver = resolver_for(http, discord_ids=FakeDiscordIds(known=False))

    assert await resolver.actor(1, 10) is None
    assert http.calls == []


@pytest.mark.parametrize(("kind", "status"), [(Forbidden, 403), (NotFound, 404)])
async def test_member_returns_none_when_member_is_not_accessible(kind: type[HTTPException], status: int) -> None:
    """Interactive callers receive no member for either absence or an unreadable guild."""
    http = StubHTTPClient(discord_error(kind, status))
    resolver = resolver_for(http)

    assert await resolver.actor(1, 10) is None


async def test_a_negative_result_is_cached_like_a_positive_one() -> None:
    http = StubHTTPClient(discord_error(NotFound, 404, code=10007))
    resolver = resolver_for(http, clock=lambda: 100.0)

    assert await resolver.actor(1, 10) is None
    assert await resolver.actor(1, 10) is None
    assert len(http.calls) == 1


@pytest.mark.parametrize(("kind", "status", "code"), [(Forbidden, 403, 0), (NotFound, 404, 10004), (NotFound, 404, 0)])
async def test_recount_retries_unreadable_members_and_accepts_confirmed_absence(
    kind: type[HTTPException], status: int, code: int
) -> None:
    resolver = resolver_for(StubHTTPClient(discord_error(kind, status, code), discord_error(NotFound, 404, code=10007)))
    with pytest.raises(DiscordMemberServiceUnavailableError):
        await resolver.member(10, 7)
    assert await resolver.member(10, 7) is None


async def test_member_caches_successful_lookup_for_five_minutes() -> None:
    now = [100.0]
    http = StubHTTPClient({"roles": ["1"]}, {"roles": ["2"]})
    resolver = resolver_for(http, clock=lambda: now[0])

    first = await resolver.actor(1, 10)
    now[0] = 399.9
    cached = await resolver.actor(1, 10)
    now[0] = 400.0
    refreshed = await resolver.actor(1, 10)

    assert first is not None
    assert first.discord_role_ids == frozenset({1})
    assert cached == first
    assert refreshed is not None
    assert refreshed.discord_role_ids == frozenset({2})
    assert len(http.calls) == 2


@pytest.mark.parametrize(
    "error",
    [
        RateLimited(120.0),
        discord_error(DiscordServerError, 503),
        discord_error(HTTPException, 500),
        aiohttp.ClientConnectionError("refused"),
        TimeoutError(),
    ],
)
async def test_member_raises_typed_unavailable_error(error: Exception) -> None:
    """Rate-limit exhaustion, server errors, and transport failures use the same unavailable error."""
    resolver = resolver_for(StubHTTPClient(error))

    with pytest.raises(DiscordMemberServiceUnavailableError, match="Discord member lookup failed"):
        await resolver.actor(1, 10)


@pytest.mark.parametrize("payload", [{"roles": "11"}, {"roles": ["not-a-snowflake"]}, {}, "not-a-member"])
async def test_member_rejects_malformed_payload(payload: Any) -> None:
    resolver = resolver_for(StubHTTPClient(payload))

    with pytest.raises(DiscordMemberServiceUnavailableError, match="malformed"):
        await resolver.actor(1, 10)


class RecordedRequests:
    """Replaces `HTTPClient.request` beneath the lazy-login client, answering the login route first."""

    def __init__(self, *login_results: object) -> None:
        self.routes: list[str] = []
        self._login_results = list(login_results)

    async def request(self, route: Route, **kwargs: Any) -> Any:
        self.routes.append(route.url)
        if route.path == "/users/@me":
            result = self._login_results.pop(0) if self._login_results else {"id": "99"}
            if isinstance(result, BaseException):
                raise result
            return result
        return {"roles": []}


async def test_the_client_logs_in_once_on_its_first_request(monkeypatch: pytest.MonkeyPatch) -> None:
    requests = RecordedRequests()
    monkeypatch.setattr(HTTPClient, "request", requests.request)
    client = rest_client("token", api_url="http://127.0.0.1:8102/discord/api")
    resolver = DiscordRestGuildMembers(client, discord_ids=FakeDiscordIds(), cache_ttl_seconds=0)

    await resolver.actor(1, 10)
    await resolver.actor(1, 10)
    await client.close()

    assert requests.routes == [
        "http://127.0.0.1:8102/discord/api/users/@me",
        "http://127.0.0.1:8102/discord/api/guilds/10/members/7",
        "http://127.0.0.1:8102/discord/api/guilds/10/members/7",
    ]


async def test_configured_client_can_reuse_a_route(monkeypatch: pytest.MonkeyPatch) -> None:
    requests = RecordedRequests()
    monkeypatch.setattr(HTTPClient, "request", requests.request)
    client = rest_client("token", api_url="http://localhost/api")
    route = Route("GET", "/guilds/10")
    try:
        await client.http.request(route)
        await client.http.request(route)
    finally:
        await client.close()

    assert requests.routes[1:] == ["http://localhost/api/guilds/10"] * 2
    assert route.url == f"{Route.BASE}/guilds/10"


async def test_a_failed_login_is_retried_by_the_next_request(monkeypatch: pytest.MonkeyPatch) -> None:
    requests = RecordedRequests(discord_error(DiscordServerError, 503))
    monkeypatch.setattr(HTTPClient, "request", requests.request)
    client = rest_client("token")
    resolver = DiscordRestGuildMembers(client, discord_ids=FakeDiscordIds())

    with pytest.raises(DiscordMemberServiceUnavailableError, match="lookup failed"):
        await resolver.actor(1, 10)
    actor = await resolver.actor(2, 10)
    await client.close()

    assert actor is not None
    assert [url.removeprefix(Route.BASE) for url in requests.routes] == [
        "/users/@me",
        "/users/@me",
        "/guilds/10/members/14",
    ]


async def test_a_closed_client_refuses_requests_instead_of_logging_in_again() -> None:
    client = rest_client("token")
    resolver = DiscordRestGuildMembers(client, discord_ids=FakeDiscordIds())

    await client.close()

    with pytest.raises(DiscordMemberServiceUnavailableError, match="shut down"):
        await resolver.actor(1, 10)


class TestConfiguredBase:
    """URL rewriting for member and login routes."""

    def test_the_default_base_leaves_routes_untouched(self) -> None:
        route = Route("GET", "/guilds/{guild_id}/members/{member_id}", guild_id=10, member_id=7)

        assert rebased_url(Route.BASE, route.url) == f"{Route.BASE}/guilds/10/members/7"

    def test_a_configured_base_replaces_the_prefix(self) -> None:
        route = Route("GET", "/guilds/{guild_id}/members/{member_id}", guild_id=10, member_id=7)

        rebased = rebased_url("http://127.0.0.1:8102/discord/api", route.url)

        assert rebased == "http://127.0.0.1:8102/discord/api/guilds/10/members/7"

    def test_login_is_rebased_too(self) -> None:
        """The login route needs the same base override as member requests."""
        assert rebased_url("http://127.0.0.1:8102/discord/api", Route("GET", "/users/@me").url) == (
            "http://127.0.0.1:8102/discord/api/users/@me"
        )

    def test_rate_limit_buckets_do_not_mention_the_host(self) -> None:
        """The route key excludes the host, so rewriting the URL preserves that bucket identity."""
        route = Route("GET", "/guilds/{guild_id}/members/{member_id}", guild_id=10, member_id=7)

        assert route.key == "GET /guilds/{guild_id}/members/{member_id}"


async def test_an_unreadable_guild_proves_no_membership() -> None:
    http = StubHTTPClient(discord_error(Forbidden, 403))
    resolver = resolver_for(http)

    assert await resolver.actor(1, 10) is None


async def test_concurrent_first_requests_wait_for_completed_login(monkeypatch: pytest.MonkeyPatch) -> None:
    started = asyncio.Event()
    release = asyncio.Event()
    second_started = asyncio.Event()
    logins = 0
    members: list[str] = []

    async def request(http: HTTPClient, route: Route, **kwargs: Any) -> Any:
        nonlocal logins
        if route.path == "/users/@me":
            logins += 1
            started.set()
            await release.wait()
            return {"id": "99"}
        members.append(route.url)
        return {"roles": []}

    monkeypatch.setattr(HTTPClient, "request", request)
    client = rest_client("token")

    async def fetch(index: int) -> None:
        if index == 2:
            second_started.set()
        await client.http.get_member(10, 7)

    try:
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(fetch, 1)
            await started.wait()
            tasks.start_soon(fetch, 2)
            await second_started.wait()
            assert not members
            release.set()
        assert logins == 1
        assert len(members) == 2
    finally:
        await client.close()


async def test_cancelled_login_can_be_retried(monkeypatch: pytest.MonkeyPatch) -> None:
    requests = RecordedRequests(asyncio.CancelledError())
    monkeypatch.setattr(HTTPClient, "request", requests.request)
    client = rest_client("token")
    try:
        with pytest.raises(asyncio.CancelledError):
            await client.http.get_member(10, 7)
        assert await client.http.get_member(10, 7) == {"roles": []}
    finally:
        await client.close()


async def test_cached_membership_does_not_cache_the_account() -> None:
    http = StubHTTPClient({"roles": ["11"]})
    identities = FakeDiscordIds()
    identities.discord_id_for = AsyncMock(return_value=7)
    resolver = resolver_for(http, discord_ids=identities)
    first = await resolver.actor(1, 10)
    second = await resolver.actor(2, 10)
    assert first is not None
    assert first.account_id == 1
    assert second is not None
    assert second.account_id == 2
    assert http.calls == [(10, 7)]
