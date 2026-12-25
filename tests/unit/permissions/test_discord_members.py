"""Discord member lookups, caching, and the gateway-less client's login and shutdown.

Script discord.py HTTP responses to check how interactive lookups and background
weight refreshes distinguish absent members from unavailable membership information.
"""

import asyncio
from typing import Any, cast
from unittest.mock import AsyncMock

import anyio
import discord
import pytest
from aiohttp import ClientResponse
from discord.errors import Forbidden, HTTPException, NotFound
from discord.http import HTTPClient, Route

from squid.core.permissions.errors import DiscordMemberServiceUnavailableError
from squid.core.permissions.infrastructure.discord_members import (
    DiscordRestGuildMembers,
)
from squid.core.voting.domain import GuildMember, Voter, VoteRejection
from squid.discord_rest import RestOnlyClient, rest_client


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
        self.bans: dict[int, Any] = {}
        self.ban_calls: list[int] = []
        self.closes = 0

    async def get_member(self, guild_id: int, member_id: int) -> Any:
        self.calls.append((guild_id, member_id))
        result = self._results.pop(0) if len(self._results) > 1 else self._results[0]
        if isinstance(result, BaseException):
            raise result
        return result

    async def get_ban(self, user_id: int, guild_id: int) -> Any:
        self.ban_calls.append(user_id)
        result = self.bans.get(user_id, discord_error(NotFound, 404, code=10026))
        if isinstance(result, BaseException):
            raise result
        return result

    async def get_guild(self, guild_id: int, *, with_counts: bool) -> Any:
        manage = discord.Permissions(manage_guild=True).value
        return {
            "owner_id": "1",
            "roles": [{"id": str(guild_id), "permissions": "0"}, {"id": "22", "permissions": str(manage)}],
        }

    async def close(self) -> None:
        self.closes += 1


class FakeDiscordIds:
    """Maps every account to `account_id * 7`, so the two ids stay distinguishable."""

    def __init__(self, *, known: bool = True) -> None:
        self._known = known

    async def discord_ids_for(self, account_id: int) -> tuple[int, ...]:
        return (account_id * 7,) if self._known else ()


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


@pytest.mark.parametrize(("kind", "status"), [(Forbidden, 403), (NotFound, 404)])
async def test_member_returns_none_when_member_is_not_accessible(kind: type[HTTPException], status: int) -> None:
    """Interactive callers receive no member for either absence or an unreadable guild."""
    http = StubHTTPClient(discord_error(kind, status))
    resolver = resolver_for(http)

    assert await resolver.actor(1, 10) is None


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


@pytest.mark.parametrize(
    ("user_id", "role", "manages"),
    [
        pytest.param(7, "22", True, id="manager role"),
        pytest.param(7, "11", False, id="ordinary member"),
        pytest.param(1, "11", True, id="owner"),
    ],
)
async def test_a_member_manages_the_guild_through_a_role_or_by_owning_it(
    user_id: int, role: str, manages: bool
) -> None:
    member = await resolver_for(StubHTTPClient({"roles": [role]})).member(10, user_id)
    assert member == GuildMember(user_id, frozenset({int(role)}), manages)


async def test_only_people_who_are_not_members_are_checked_for_bans_on_every_identity() -> None:
    http = StubHTTPClient({"roles": ["11"]}, discord_error(NotFound, 404, code=10007))
    http.bans = {8: {"user": {"id": "8"}}}
    identities = FakeDiscordIds()
    identities.discord_ids_for = AsyncMock(return_value=(7, 8))
    resolver = resolver_for(http, discord_ids=identities)

    assert await resolver.voter_member(10, Voter.account(1), fresh=True) == GuildMember(7, frozenset({11}))
    assert http.ban_calls == []
    assert await resolver.voter_member(10, Voter.account(1), fresh=True) is VoteRejection.BANNED
    assert http.ban_calls == [7, 8]
    assert await resolver.voter_member(10, Voter.discord(7), fresh=True) is None


async def test_unreadable_bans_let_people_vote_and_are_reported_once(caplog: pytest.LogCaptureFixture) -> None:
    now = [0.0]
    http = StubHTTPClient(discord_error(NotFound, 404, code=10007))
    http.bans = {7: discord_error(Forbidden, 403, code=50013)}
    resolver = resolver_for(http, clock=lambda: now[0])

    for now[0] in (0.0, 1.0, 300.0):
        assert await resolver.voter_member(10, Voter.discord(7), fresh=True) is None
    assert len(http.ban_calls) == 2
    assert [record.levelname for record in caplog.records] == ["ERROR"]

    # An outage is not a missing permission, so the vote must fail and be retried.
    now[0] = 600.0
    http.bans = {7: discord_error(HTTPException, 503)}
    with pytest.raises(DiscordMemberServiceUnavailableError):
        await resolver.voter_member(10, Voter.discord(7), fresh=True)


async def test_cached_membership_does_not_cache_the_account() -> None:
    http = StubHTTPClient({"roles": ["11"]})
    identities = FakeDiscordIds()
    identities.discord_ids_for = AsyncMock(return_value=(7,))
    resolver = resolver_for(http, discord_ids=identities)
    first = await resolver.actor(1, 10)
    second = await resolver.actor(2, 10)
    assert first is not None
    assert first.account_id == 1
    assert second is not None
    assert second.account_id == 2
    assert http.calls == [(10, 7)]
