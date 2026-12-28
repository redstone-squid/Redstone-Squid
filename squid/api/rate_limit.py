"""Limit HTTP traffic by recent request counts, shared through Redis when available.

A policy gives a request limit and rolling time window; each caller or IP address
has its own history for that policy. Middleware checks the IP quota before
authentication. A route dependency then checks caller and operation-specific
quotas together. The IP check has already consumed capacity even if a later
check rejects the request. Both stages contribute to the response headers.
"""

import asyncio
import hashlib
import logging
import math
import re
from collections import OrderedDict, deque
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from time import monotonic
from typing import Protocol, cast, override
from uuid import uuid4

from litestar import Request, Response
from litestar.datastructures import MutableScopeHeaders
from litestar.di import NamedDependency
from litestar.params import SkipValidation
from litestar.types import ASGIApp, Message, Receive, Scope, Send
from redis.asyncio import Redis
from redis.asyncio.retry import Retry
from redis.backoff import NoBackoff
from redis.exceptions import RedisError, ResponseError

from squid.api.errors import handle_squid_error
from squid.api.exports import EXPORT_PATHS
from squid.api.security import Caller, current_caller
from squid.config import RateLimitConfig
from squid.core.errors import RateLimitedError
from squid.core.observability import add_counter

logger = logging.getLogger(__name__)

_KEY_PREFIX = "{squid-rate-limit}:v1"
_WRITE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
_VOTE_WRITE_PATH = "/v1/vote-sessions/{vote_session_id}/votes"
_RECORD_SAVE_PATH = "/v1/records/openings"
_SUGGEST_PATH = "/v1/suggest/{source}"
_RENDER_PATH = "/v1/builds/{build_id}/schematics/render"
_REPORT_PATHS = frozenset({"/v1/review-queues/reports", "/v1/review-queues/reports/records/{record_id}"})
_MINECRAFT_CHALLENGE_START_PATHS = frozenset(
    {
        "/v1/minecraft/auth/paper/challenges",
        "/v1/minecraft/auth/fabric/challenges",
    }
)
_MINECRAFT_CHALLENGE_EXCHANGE_PATHS = frozenset(
    {
        "/v1/minecraft/auth/paper/challenges/exchange",
        "/v1/minecraft/auth/fabric/challenges/exchange",
    }
)
_MINECRAFT_CHALLENGE_APPROVAL_PATH = "/v1/minecraft/auth/challenges/approval"
_CLI_ENROLLMENT_EXCHANGE_PATH = "/v1/cli/auth/enrollments/exchange"
_BYPASS_PATHS = frozenset({"/livez", "/health", "/readyz"})
_POLICY_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")

_SLIDING_WINDOW_SCRIPT = """
local time = redis.call('TIME')
local now_ms = (tonumber(time[1]) * 1000) + math.floor(tonumber(time[2]) / 1000)
local request_id = ARGV[(#KEYS * 2) + 1]
local counts = {}
local oldest = {}
local blocked = {}
local allowed = 1

for index = 1, #KEYS do
    local limit = tonumber(ARGV[((index - 1) * 2) + 1])
    local window_ms = tonumber(ARGV[((index - 1) * 2) + 2])
    redis.call('ZREMRANGEBYSCORE', KEYS[index], '-inf', now_ms - window_ms)
    counts[index] = redis.call('ZCARD', KEYS[index])
    blocked[index] = counts[index] >= limit
    if blocked[index] then
        allowed = 0
    end
    local first = redis.call('ZRANGE', KEYS[index], 0, 0, 'WITHSCORES')
    if #first > 0 then
        oldest[index] = tonumber(first[2])
    end
end

if allowed == 1 then
    for index = 1, #KEYS do
        local window_ms = tonumber(ARGV[((index - 1) * 2) + 2])
        redis.call('ZADD', KEYS[index], now_ms, request_id .. ':' .. index)
        redis.call('PEXPIRE', KEYS[index], window_ms)
        counts[index] = counts[index] + 1
        if oldest[index] == nil then
            oldest[index] = now_ms
        end
    end
end

local result = {allowed}
for index = 1, #KEYS do
    local limit = tonumber(ARGV[((index - 1) * 2) + 1])
    local window_ms = tonumber(ARGV[((index - 1) * 2) + 2])
    local remaining = math.max(0, limit - counts[index])
    local reset_ms = window_ms
    if oldest[index] ~= nil then
        reset_ms = math.max(1, oldest[index] + window_ms - now_ms)
    end
    table.insert(result, remaining)
    table.insert(result, math.max(1, math.ceil(reset_ms / 1000)))
    table.insert(result, allowed == 0 and blocked[index] and 1 or 0)
end
return result
"""


@dataclass(frozen=True, slots=True)
class RateLimitPolicy:
    """One exact request quota over a rolling window."""

    name: str
    limit: int
    window_seconds: int

    def __post_init__(self) -> None:
        if _POLICY_NAME.fullmatch(self.name) is None:
            msg = f"Rate-limit policy name {self.name!r} is not a token-safe identifier."
            raise ValueError(msg)
        if self.limit < 1 or self.window_seconds < 1:
            msg = "Rate-limit policies require positive limits and windows."
            raise ValueError(msg)


@dataclass(frozen=True, slots=True)
class RateLimitRequest:
    """Apply one policy to a stable caller identity."""

    policy: RateLimitPolicy
    identity: str


@dataclass(frozen=True, slots=True)
class RateLimitState:
    """Quota state after an accepted request or at a rejection boundary."""

    policy: RateLimitPolicy
    remaining: int
    reset_after: int
    """Seconds until the oldest request leaves the window, or a full window if empty."""
    blocked: bool = False


@dataclass(frozen=True, slots=True)
class RateLimitDecision:
    """Atomic decision across every policy applicable to a request."""

    allowed: bool
    states: tuple[RateLimitState, ...]

    @property
    def retry_after(self) -> int:
        """Return the longest wait in seconds among blocking policies, or one if none blocked."""
        return max((state.reset_after for state in self.states if state.blocked), default=1)


@dataclass(frozen=True, slots=True)
class ApiRateLimitPolicies:
    """Named policies selected by the API transport."""

    ip: RateLimitPolicy
    caller: RateLimitPolicy
    write: RateLimitPolicy
    vote: RateLimitPolicy
    suggest: RateLimitPolicy
    render: RateLimitPolicy
    export: RateLimitPolicy
    minecraft_challenge_start: RateLimitPolicy
    minecraft_challenge_exchange: RateLimitPolicy
    minecraft_challenge_approval: RateLimitPolicy
    cli_enrollment_exchange: RateLimitPolicy
    anonymous_report: RateLimitPolicy
    record_save: RateLimitPolicy

    @classmethod
    def from_config(cls, config: RateLimitConfig) -> ApiRateLimitPolicies:
        window = config.window_seconds
        return cls(
            ip=RateLimitPolicy("ip", config.ip_requests, window),
            # The emitted token is a public header contract and remains stable for the
            # deprecation window even though configuration now says "caller".
            caller=RateLimitPolicy("principal", config.caller_requests, window),
            write=RateLimitPolicy("write", config.write_requests, window),
            vote=RateLimitPolicy("vote", config.vote_requests, window),
            suggest=RateLimitPolicy("suggest", config.suggest_requests, window),
            render=RateLimitPolicy("render", config.render_requests, window),
            export=RateLimitPolicy("export", config.export_requests, window),
            minecraft_challenge_start=RateLimitPolicy(
                "minecraft-challenge-start",
                config.minecraft_challenge_start_requests,
                window,
            ),
            minecraft_challenge_exchange=RateLimitPolicy(
                "minecraft-challenge-exchange",
                config.minecraft_challenge_exchange_requests,
                window,
            ),
            minecraft_challenge_approval=RateLimitPolicy(
                "minecraft-challenge-approval",
                config.minecraft_challenge_approval_requests,
                window,
            ),
            cli_enrollment_exchange=RateLimitPolicy(
                "cli-enrollment-exchange", config.cli_enrollment_exchange_requests, window
            ),
            anonymous_report=RateLimitPolicy("anonymous-report", config.anonymous_report_requests, 3600),
            record_save=RateLimitPolicy("record-save", config.record_save_requests, 86_400),
        )


class RateLimiter(Protocol):
    """Check all policies together and consume capacity only if all allow the request.

    Each policy and identity pair must appear at most once in a check. Returned
    states follow request order. An empty sequence is allowed without consumption.
    """

    async def check(self, requests: Sequence[RateLimitRequest]) -> RateLimitDecision: ...


class LocalSlidingWindowRateLimiter(RateLimiter):
    """Track recent requests in this process for Redis fallback enforcement.

    Keep at most `max_keys` policy/identity pairs. Adding another pair evicts the
    least recently used one and loses its history, so this is a bounded fallback
    rather than a substitute for shared enforcement across processes.
    """

    def __init__(
        self,
        *,
        max_keys: int = 2_048,
        clock: Callable[[], float] = monotonic,
    ) -> None:
        self._max_keys = max_keys
        self._clock = clock
        self._events: OrderedDict[str, deque[float]] = OrderedDict()
        self._lock = asyncio.Lock()

    @override
    async def check(self, requests: Sequence[RateLimitRequest]) -> RateLimitDecision:
        """Check and record all policies without partially consuming a rejected request."""
        if not requests:
            return RateLimitDecision(allowed=True, states=())
        now = self._clock()
        async with self._lock:
            prepared: list[tuple[RateLimitRequest, str, deque[float]]] = []
            for request in requests:
                storage_key = _storage_key(request)
                events = self._events.get(storage_key, deque())
                cutoff = now - request.policy.window_seconds
                while events and events[0] <= cutoff:
                    events.popleft()
                if storage_key in self._events:
                    if events:
                        self._events.move_to_end(storage_key)
                    else:
                        del self._events[storage_key]
                prepared.append((request, storage_key, events))

            allowed = all(len(events) < request.policy.limit for request, _, events in prepared)
            if allowed:
                for _request, storage_key, events in prepared:
                    if storage_key not in self._events:
                        while len(self._events) >= self._max_keys:
                            self._events.popitem(last=False)
                        self._events[storage_key] = events
                    events.append(now)
                    self._events.move_to_end(storage_key)

            states = tuple(
                RateLimitState(
                    policy=request.policy,
                    remaining=max(0, request.policy.limit - len(events)),
                    reset_after=_reset_after(events, now, request.policy.window_seconds),
                    blocked=not allowed and len(events) >= request.policy.limit,
                )
                for request, _, events in prepared
            )
            return RateLimitDecision(allowed, states)


class RedisSlidingWindowRateLimiter(RateLimiter):
    """Exact cross-process limiter implemented by one atomic Redis script."""

    def __init__(self, client: Redis) -> None:
        self._client = client
        self._script = client.register_script(_SLIDING_WINDOW_SCRIPT)

    @override
    async def check(self, requests: Sequence[RateLimitRequest]) -> RateLimitDecision:
        if not requests:
            return RateLimitDecision(allowed=True, states=())
        keys = [_storage_key(request) for request in requests]
        args: list[int | str] = []
        for request in requests:
            args.extend((request.policy.limit, request.policy.window_seconds * 1000))
        args.append(uuid4().hex)
        raw_result = await self._script(keys=keys, args=args)
        if not isinstance(raw_result, list) or len(raw_result) != 1 + len(requests) * 3:
            msg = "Redis returned a malformed rate-limit decision."
            raise ResponseError(msg)
        values = [_redis_integer(value) for value in cast(list[object], raw_result)]
        allowed = values[0] == 1
        states = tuple(
            RateLimitState(
                policy=request.policy,
                remaining=values[1 + index * 3],
                reset_after=values[2 + index * 3],
                blocked=values[3 + index * 3] == 1,
            )
            for index, request in enumerate(requests)
        )
        return RateLimitDecision(allowed, states)


class DistributedRateLimiter(RateLimiter):
    """Use Redis when available and retain local request history for outages.

    A Redis rejection returns immediately. A Redis acceptance must also pass the
    local check, so local history can reject requests while Redis recovers. During
    an outage, each process enforces its own limits until a retry succeeds.
    """

    def __init__(
        self,
        local: LocalSlidingWindowRateLimiter,
        redis: RateLimiter | None = None,
        *,
        redis_client: Redis | None = None,
        retry_seconds: float = 5.0,
        clock: Callable[[], float] = monotonic,
    ) -> None:
        self._local = local
        self._redis = redis
        self._redis_client = redis_client
        self._retry_seconds = retry_seconds
        self._clock = clock
        self._degraded = False
        self._retry_at = 0.0
        self._probe_lock = asyncio.Lock()

    @override
    async def check(self, requests: Sequence[RateLimitRequest]) -> RateLimitDecision:
        """Return a rejection from either backend, or Redis state when both accept."""
        if self._redis is None:
            return self._record(await self._local.check(requests), backend="local")

        if self._degraded:
            if self._clock() < self._retry_at or self._probe_lock.locked():
                return self._record(await self._local.check(requests), backend="local")
            async with self._probe_lock:
                if self._clock() < self._retry_at:
                    return self._record(await self._local.check(requests), backend="local")
                redis_decision = await self._try_redis(requests)
        else:
            redis_decision = await self._try_redis(requests)

        if redis_decision is None:
            return self._record(await self._local.check(requests), backend="local")
        if not redis_decision.allowed:
            return self._record(redis_decision, backend="redis")

        local_decision = await self._local.check(requests)
        if not local_decision.allowed:
            return self._record(local_decision, backend="local")
        return self._record(redis_decision, backend="redis")

    async def aclose(self) -> None:
        """Close the process-owned Redis connection pool."""
        if self._redis_client is not None:
            await self._redis_client.aclose()

    async def _try_redis(self, requests: Sequence[RateLimitRequest]) -> RateLimitDecision | None:
        assert self._redis is not None
        try:
            decision = await self._redis.check(requests)
        except RedisError, OSError:
            if not self._degraded:
                logger.warning("Redis rate limiting is unavailable; using the process-local fallback")
                add_counter("squid.api.rate_limit.backend_transitions", attributes={"squid.backend": "local"})
            self._degraded = True
            self._retry_at = self._clock() + self._retry_seconds
            return None
        if self._degraded:
            logger.info("Redis rate limiting recovered; distributed enforcement resumed")
            add_counter("squid.api.rate_limit.backend_transitions", attributes={"squid.backend": "redis"})
        self._degraded = False
        self._retry_at = 0.0
        return decision

    @staticmethod
    def _record(decision: RateLimitDecision, *, backend: str) -> RateLimitDecision:
        add_counter(
            "squid.api.rate_limit.decisions",
            attributes={
                "squid.backend": backend,
                "squid.outcome": "allowed" if decision.allowed else "denied",
                "squid.policies": ",".join(state.policy.name for state in decision.states),
            },
        )
        return decision


def open_redis(config: RateLimitConfig) -> Redis | None:
    """Return a client for the configured Redis that fails fast, or None without one. The caller closes it."""
    if config.redis_url is None:
        return None
    return Redis.from_url(
        config.redis_url.get_secret_value(),
        socket_connect_timeout=config.redis_timeout_seconds,
        socket_timeout=config.redis_timeout_seconds,
        retry=Retry(NoBackoff(), 0),
        retry_on_timeout=False,
        max_connections=20,
    )


def create_rate_limiter(config: RateLimitConfig) -> tuple[DistributedRateLimiter, ApiRateLimitPolicies]:
    """Create one process-owned limiter and its immutable policy set."""
    local = LocalSlidingWindowRateLimiter(max_keys=config.local_max_keys)
    policies = ApiRateLimitPolicies.from_config(config)
    client = open_redis(config)
    if client is None:
        logger.info("No Redis rate-limit URL is configured; using process-local enforcement")
        return DistributedRateLimiter(local), policies

    redis_limiter = RedisSlidingWindowRateLimiter(client)
    return (
        DistributedRateLimiter(
            local,
            redis_limiter,
            redis_client=client,
            retry_seconds=config.redis_retry_seconds,
        ),
        policies,
    )


class RateLimitMiddleware:
    """Enforce the pre-authentication IP ceiling and publish quota headers."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        request = Request(scope, receive=receive)
        if request.method == "OPTIONS" or request.url.path in _BYPASS_PATHS:
            await self.app(scope, receive, send)
            return
        if not hasattr(request.app.state, "rate_limiter"):
            # Schema loaders may inspect OpenAPI without entering the ASGI lifespan.
            await self.app(scope, receive, send)
            return

        limiter, policies = _limiter_state(request)
        decision = await limiter.check((RateLimitRequest(policies.ip, _client_identity(request)),))
        request.state.rate_limit_states = list(decision.states)
        if not decision.allowed:
            response = handle_squid_error(request, RateLimitedError(decision.retry_after))
            _set_rate_limit_headers(response, _states(request))
            await response.to_asgi_response(app=None, request=request)(scope, receive, send)
            return

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = render_rate_limit_headers(_states(request))
                mutable = MutableScopeHeaders.from_message(message)
                if headers is not None:
                    mutable["RateLimit-Policy"] = headers.policy
                    mutable["RateLimit"] = headers.state
            await send(message)

        await self.app(scope, receive, send_with_headers)


async def enforce_route_rate_limits(
    request: Request,
    caller: NamedDependency[SkipValidation[Caller]],
) -> None:
    """Apply caller quotas and the quota for this operation."""
    if request.state.get("route_rate_limits_checked", False):
        return
    request.state.route_rate_limits_checked = True
    limiter, policies = _limiter_state(request)
    checks: list[RateLimitRequest] = []
    identity = caller.subject if caller.kind != "anonymous" else _client_identity(request)
    if caller.acting_context is not None and caller.acting_context.session_id is not None:
        identity = caller.acting_context.operator.key
    if caller.kind != "anonymous":
        checks.append(RateLimitRequest(policies.caller, identity))
    route_path = request.scope.get("path_template")
    request_path = request.url.path
    if request_path in _MINECRAFT_CHALLENGE_START_PATHS:
        checks.append(RateLimitRequest(policies.minecraft_challenge_start, identity))
    elif request_path in _MINECRAFT_CHALLENGE_EXCHANGE_PATHS:
        checks.append(RateLimitRequest(policies.minecraft_challenge_exchange, identity))
    elif request_path == _MINECRAFT_CHALLENGE_APPROVAL_PATH:
        checks.append(RateLimitRequest(policies.minecraft_challenge_approval, identity))
    elif request_path == _CLI_ENROLLMENT_EXCHANGE_PATH:
        checks.append(RateLimitRequest(policies.cli_enrollment_exchange, identity))
    elif request.method in _WRITE_METHODS:
        checks.append(RateLimitRequest(policies.write, identity))
    if caller.kind == "anonymous" and request.method == "POST" and route_path in _REPORT_PATHS:
        # Each lands in the moderators' inbox, and nothing ties one to the next.
        checks.append(RateLimitRequest(policies.anonymous_report, identity))
    if request.method == "POST" and route_path == _RECORD_SAVE_PATH:
        # Every rebuild computes each saved record again, for good.
        checks.append(RateLimitRequest(policies.record_save, f"account:{caller.account_id}"))
    if caller.kind != "anonymous" and route_path == _VOTE_WRITE_PATH:
        checks.append(RateLimitRequest(policies.vote, identity))
    if route_path == _SUGGEST_PATH:
        # Limit suggestion traffic separately as well as counting it against
        # the authenticated caller's general quota.
        checks.append(RateLimitRequest(policies.suggest, identity))
    if route_path == _RENDER_PATH:
        # A read by HTTP method, but each miss occupies the native engine for seconds, so it
        # is metered like a write rather than like the listing next to it.
        checks.append(RateLimitRequest(policies.render, identity))
    if request.method == "GET" and route_path in EXPORT_PATHS:
        export_identity = f"account:{caller.account_id}" if caller.account_id is not None else identity
        checks.append(RateLimitRequest(policies.export, export_identity))
    if not checks:
        return

    decision = await limiter.check(checks)
    _states(request).extend(decision.states)
    if not decision.allowed:
        raise RateLimitedError(decision.retry_after)


def _limiter_state(request: Request) -> tuple[DistributedRateLimiter, ApiRateLimitPolicies]:
    return (
        cast(DistributedRateLimiter, request.app.state.rate_limiter),
        cast(ApiRateLimitPolicies, request.app.state.rate_limit_policies),
    )


def _states(request: Request) -> list[RateLimitState]:
    states = getattr(request.state, "rate_limit_states", None)
    if states is None:
        states = []
        request.state.rate_limit_states = states
    return cast(list[RateLimitState], states)


def _client_identity(request: Request) -> str:
    host = request.client.host if request.client is not None else "unknown"
    return f"ip:{host.casefold()}"


def _storage_key(request: RateLimitRequest) -> str:
    identity_hash = hashlib.sha256(request.identity.encode()).hexdigest()
    return f"{_KEY_PREFIX}:{request.policy.name}:{identity_hash}"


def _reset_after(events: deque[float], now: float, window_seconds: int) -> int:
    if not events:
        return window_seconds
    return max(1, math.ceil(events[0] + window_seconds - now))


def _redis_integer(value: object) -> int:
    if not isinstance(value, int | bytes | str):
        msg = "Redis returned a non-integer rate-limit value."
        raise ResponseError(msg)
    return int(value)


@dataclass(frozen=True, slots=True)
class RateLimitHeaderValues:
    """Stable serialized quota headers for one atomic decision."""

    policy: str
    state: str


def render_rate_limit_headers(states: Sequence[RateLimitState]) -> RateLimitHeaderValues | None:
    """Render both structured quota fields in decision order."""
    if not states:
        return None
    return RateLimitHeaderValues(
        policy=", ".join(
            f'"{state.policy.name}";q={state.policy.limit};w={state.policy.window_seconds}' for state in states
        ),
        state=", ".join(f'"{state.policy.name}";r={state.remaining};t={state.reset_after}' for state in states),
    )


def _set_rate_limit_headers(response: Response, states: Sequence[RateLimitState]) -> None:
    headers = render_rate_limit_headers(states)
    if headers is not None:
        response.headers["RateLimit-Policy"] = headers.policy
        response.headers["RateLimit"] = headers.state


async def enforce_route_rate_limits_before_request(request: Request) -> None:
    """Apply authenticated route quotas from a native request hook."""
    await enforce_route_rate_limits(request, await current_caller(request))
