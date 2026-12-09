"""Persist token-fenced build leases in the caller's transaction."""

from collections.abc import Callable, Collection
from uuid import UUID

from sqlalchemy import func, or_, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from squid.core.builds.models import Build


class PostgresBuildLockRepository:
    """Change five-minute build leases within the caller's transaction."""

    def __init__(self, active_session: Callable[[], AsyncSession]) -> None:
        self._active_session = active_session

    async def acquire(self, build_id: int, token: UUID) -> bool:
        """Claim an unlocked or expired build; return False if busy or missing."""
        session = self._active_session()
        acquired = await session.scalar(
            update(Build)
            .where(Build.id == build_id, or_(Build.lock_token.is_(None), Build.lock_expires_at < func.now()))
            .values(locked_at=func.now(), lock_token=token, lock_expires_at=func.now() + text("interval '5 minutes'"))
            .returning(Build.id)
        )
        return acquired is not None

    async def release(self, build_id: int, token: UUID) -> None:
        """Clear a lease only if its token still matches this worker's claim."""
        session = self._active_session()
        await session.execute(
            update(Build)
            .where(Build.id == build_id, Build.lock_token == token)
            .values(locked_at=None, lock_token=None, lock_expires_at=None)
        )

    async def clean_stale(self) -> Collection[int]:
        """Clear expired leases using the database clock and return their build IDs."""
        session = self._active_session()
        reclaimed = await session.scalars(
            update(Build)
            .where(Build.lock_expires_at < func.now())
            .values(locked_at=None, lock_token=None, lock_expires_at=None)
            .returning(Build.id)
        )
        return tuple(reclaimed)
