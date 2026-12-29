"""PostgreSQL storage for catalogue positions."""

from collections.abc import Callable
from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from whenever import Instant

from squid.core.search.application.positions import CataloguePosition
from squid.core.search.models import SavedCataloguePosition


class PostgresCataloguePositionRepository:
    def __init__(self, active_session: Callable[[], AsyncSession]) -> None:
        self._active_session = active_session

    async def get(self, position_id: UUID, *, since: Instant) -> CataloguePosition | None:
        stored = await self._active_session().scalar(
            select(SavedCataloguePosition.position).where(
                SavedCataloguePosition.id == position_id, SavedCataloguePosition.saved_at >= since
            )
        )
        return None if stored is None else CataloguePosition.model_validate(stored)

    async def replace(self, position_id: UUID, position: CataloguePosition, *, expired_before: Instant) -> None:
        session = self._active_session()
        await session.execute(delete(SavedCataloguePosition).where(SavedCataloguePosition.saved_at < expired_before))
        values = {"position": position.model_dump(mode="json", exclude_defaults=True), "saved_at": Instant.now()}
        await session.execute(
            insert(SavedCataloguePosition)
            .values(id=position_id, **values)
            .on_conflict_do_update(index_elements=[SavedCataloguePosition.id], set_=values)
        )
