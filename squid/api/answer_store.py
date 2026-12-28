"""Share cached answers between API processes through Redis."""

import logging
from collections.abc import Awaitable, Callable
from time import monotonic
from uuid import uuid4

from redis.asyncio import Redis
from redis.exceptions import RedisError

logger = logging.getLogger(__name__)


# A slow refresh may outlive its lease. Check ownership and publish in one
# command so it cannot overwrite a successor or release the successor's claim.
_PUBLISH_REFRESH = """
if redis.call("GET", KEYS[2]) ~= ARGV[1] then
    return 0
end
redis.call("SET", KEYS[1], ARGV[2], "EX", ARGV[3])
redis.call("DEL", KEYS[2])
return 1
"""


class RedisAnswerStore:
    """An `AnswerStore` in Redis, which it leaves alone for `retry_seconds` after a failure."""

    def __init__(self, client: Redis, *, retry_seconds: float) -> None:
        self._client = client
        self._publish = client.register_script(_PUBLISH_REFRESH)
        self._retry_seconds = retry_seconds
        self._retry_at = 0.0

    async def get(self, key: str) -> bytes | None:
        value = await self._try(lambda: self._client.get(key), unavailable=None)
        return value.encode() if isinstance(value, str) else value

    async def set(self, key: str, value: bytes, *, ttl_seconds: int, claim: str | None = None) -> bool:
        if claim is None:
            await self._try(lambda: self._client.set(key, value, ex=ttl_seconds), unavailable=None)
            return True
        # During an outage the caller still keeps its own answer.
        return bool(
            await self._try(
                lambda: self._publish(keys=[key, f"{key}:refresh"], args=[claim, value, ttl_seconds]), unavailable=True
            )
        )

    async def claim(self, key: str, *, ttl_seconds: int) -> str | None:
        token = uuid4().hex
        acquired = await self._try(
            lambda: self._client.set(f"{key}:refresh", token, ex=ttl_seconds, nx=True), unavailable=True
        )
        return token if acquired else None

    async def aclose(self) -> None:
        await self._client.aclose()

    async def _try[T](self, command: Callable[[], Awaitable[T]], *, unavailable: T) -> T:
        if monotonic() < self._retry_at:
            return unavailable
        try:
            return await command()
        except (RedisError, OSError) as error:
            logger.warning("Redis can't share cached answers; this process uses its own: %s", error)
            self._retry_at = monotonic() + self._retry_seconds
            return unavailable
