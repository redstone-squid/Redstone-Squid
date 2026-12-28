"""Share cached answers between API processes through Redis."""

import logging
from collections.abc import Awaitable, Callable
from time import monotonic

from redis.asyncio import Redis
from redis.exceptions import RedisError

logger = logging.getLogger(__name__)


class RedisAnswerStore:
    """An `AnswerStore` in Redis, which it leaves alone for `retry_seconds` after a failure."""

    def __init__(self, client: Redis, *, retry_seconds: float) -> None:
        self._client = client
        self._retry_seconds = retry_seconds
        self._retry_at = 0.0

    async def get(self, key: str) -> bytes | None:
        value = await self._try(lambda: self._client.get(key), unavailable=None)
        return value.encode() if isinstance(value, str) else value

    async def set(self, key: str, value: bytes, *, ttl_seconds: int) -> None:
        await self._try(lambda: self._client.set(key, value, ex=ttl_seconds), unavailable=None)

    async def claim(self, key: str, *, ttl_seconds: int) -> bool:
        return bool(await self._try(lambda: self._client.set(key, b"1", ex=ttl_seconds, nx=True), unavailable=True))

    async def release(self, key: str) -> None:
        await self._try(lambda: self._client.delete(key), unavailable=None)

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
