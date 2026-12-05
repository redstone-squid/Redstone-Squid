"""Store record categories for tests that write titles directly."""

from sqlalchemy.ext.asyncio import AsyncSession

from squid.core.records.domain.categories import CategoryIdentity, DoorShape
from squid.core.records.infrastructure.categories import category_ids


async def stored_category(session: AsyncSession, identity: CategoryIdentity | None = None) -> int:
    """Return the `record_categories` row ID of `identity`, a plain 2x2 door by default."""
    identity = identity or CategoryIdentity(DoorShape("2x2", "Door"))
    return (await category_ids(session, identity.kind, [identity]))[identity]
