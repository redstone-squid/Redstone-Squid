"""Distributed sliding-window rate limiter tests."""

from collections.abc import Sequence
from typing import override

import pytest
from litestar.testing import TestClient
from redis.exceptions import ConnectionError as RedisConnectionError

from squid.api.rate_limit import (
    DistributedRateLimiter,
    LocalSlidingWindowRateLimiter,
    RateLimitDecision,
    RateLimiter,
    RateLimitPolicy,
    RateLimitRequest,
    RateLimitState,
)
from squid.config import RateLimitConfig
from squid.core.errors import ErrorCode
from tests.unit.api.fakes import TEST_CONFIG, TEST_SYNERGY_SECRET, TEST_UUID, build_app


def request(policy: RateLimitPolicy, identity: str = "user:one") -> RateLimitRequest:
    return RateLimitRequest(policy, identity)


def allowed(policy: RateLimitPolicy) -> RateLimitDecision:
    return RateLimitDecision(
        allowed=True,
        states=(RateLimitState(policy, remaining=policy.limit - 1, reset_after=policy.window_seconds),),
    )


class StubLimiter(RateLimiter):
    def __init__(self, *results: RateLimitDecision | Exception) -> None:
        self.results = list(results)
        self.calls = 0

    @override
    async def check(self, requests: Sequence[RateLimitRequest]) -> RateLimitDecision:
        del requests
        self.calls += 1
        result = self.results.pop(0)
        if isinstance(result, Exception):
            raise result
        return result


@pytest.mark.asyncio
async def test_local_limiter_is_bounded_per_identity_and_recovers_after_window() -> None:
    now = 10.0
    policy = RateLimitPolicy("test", 2, 5)
    limiter = LocalSlidingWindowRateLimiter(clock=lambda: now)

    first = await limiter.check((request(policy),))
    second = await limiter.check((request(policy),))
    other = await limiter.check((request(policy, "user:two"),))
    denied = await limiter.check((request(policy),))

    assert (first.allowed, first.states[0].remaining) == (True, 1)
    assert (second.allowed, second.states[0].remaining) == (True, 0)
    assert other.allowed is True
    assert denied.allowed is False
    assert denied.retry_after == 5

    now = 16.0
    recovered = await limiter.check((request(policy),))
    assert recovered.allowed is True


@pytest.mark.asyncio
async def test_distributed_limiter_circuit_breaks_to_local_and_recovers(
    caplog: pytest.LogCaptureFixture,
) -> None:
    now = 0.0
    policy = RateLimitPolicy("test", 3, 5)
    redis = StubLimiter(RedisConnectionError("offline"), allowed(policy))
    local = LocalSlidingWindowRateLimiter(clock=lambda: now)
    limiter = DistributedRateLimiter(local, redis, retry_seconds=5, clock=lambda: now)

    with caplog.at_level("INFO", logger="squid.api.rate_limit"):
        first = await limiter.check((request(policy),))
        second = await limiter.check((request(policy),))
        now = 6.0
        recovered = await limiter.check((request(policy),))

    assert first.allowed is True
    assert second.allowed is True
    assert recovered.allowed is True
    assert redis.calls == 2
    assert "process-local fallback" in caplog.text
    assert "distributed enforcement resumed" in caplog.text


def test_api_ip_limit_returns_quota_headers_and_retry_after() -> None:
    config = TEST_CONFIG.model_copy(
        update={
            "rate_limit": RateLimitConfig(
                ip_requests=1,
                caller_requests=10,
                write_requests=10,
                vote_requests=10,
            )
        }
    )
    app, database = build_app(config=config)

    with TestClient(app) as client:
        # `Retry-After` is `ceil(first_event + window - now)`, so on a real clock this
        # asserts 300 only while both requests land inside the same second. Freeze the
        # clock the limiter reads: the value under test is the full window, not how
        # long the test itself took.
        app.state.rate_limiter = DistributedRateLimiter(LocalSlidingWindowRateLimiter(clock=lambda: 1_000.0))
        accepted = client.get("/v1/tags")
        denied = client.get("/v1/tags")

    assert accepted.status_code == 200
    assert accepted.headers["RateLimit-Policy"] == '"ip";q=1;w=300'
    assert accepted.headers["RateLimit"].startswith('"ip";r=0;t=')
    assert denied.status_code == 429
    assert denied.headers["Retry-After"] == "300"
    assert denied.json()["code"] == ErrorCode.RATE_LIMITED
    assert denied.json()["context"] == {"retry_after": 300}
    assert database.closed is True


def test_authenticated_write_reports_every_active_quota() -> None:
    app, _database = build_app()

    with TestClient(app) as client:
        response = client.post(
            "/verify",
            json={"uuid": str(TEST_UUID)},
            headers={"Authorization": TEST_SYNERGY_SECRET},
        )

    assert response.status_code == 201
    assert response.headers["RateLimit-Policy"] == ('"ip";q=2400;w=300, "principal";q=1200;w=300, "write";q=60;w=300')
    assert response.headers["RateLimit"].startswith('"ip";r=2399;t=')
