"""Where a reader was in the catalogue, kept briefly so an expired screen can reopen there."""

from typing import Literal, Protocol
from uuid import UUID

from pydantic import BaseModel, ConfigDict
from whenever import Instant, TimeDelta

from squid.core.search.domain import SearchMode
from squid.core.unit_of_work import UnitOfWork, UnitOfWorkFactory

RETENTION = TimeDelta(hours=7 * 24)


class CataloguePosition(BaseModel):
    """A tab of the catalogue with its search, page and open item. The defaults are where it starts."""

    model_config = ConfigDict(frozen=True)

    tab: Literal["builds", "records", "tools"] = "builds"
    query: str = ""
    typed: bool = False
    """Whether `query` is the reader's own spelling rather than one made from filters."""
    sort: str = ""
    mode: SearchMode = SearchMode.LEXICAL
    saved_filter_id: UUID | None = None
    page: int = 1
    page_size: int | None = None
    item: str | None = None
    """The list's key for the open item."""
    build_id: int | None = None
    """A build opened over the list, such as by ID or from a record."""


class CataloguePositionRepository(Protocol):
    async def get(self, position_id: UUID, *, since: Instant) -> CataloguePosition | None: ...
    async def replace(self, position_id: UUID, position: CataloguePosition, *, expired_before: Instant) -> None:
        """Store the position and delete those last saved before `expired_before`."""
        ...


class CataloguePositionUnitOfWork(UnitOfWork, Protocol):
    @property
    def catalogue_positions(self) -> CataloguePositionRepository: ...


class CataloguePositions:
    """Positions are not tied to an account. Opening one still applies the opener's own permissions."""

    def __init__(self, uow_factory: UnitOfWorkFactory[CataloguePositionUnitOfWork]) -> None:
        self._uow_factory = uow_factory

    async def get(self, position_id: UUID) -> CataloguePosition | None:
        async with self._uow_factory() as uow:
            return await uow.catalogue_positions.get(position_id, since=Instant.now() - RETENTION)

    async def save(self, position_id: UUID, position: CataloguePosition) -> None:
        async with self._uow_factory() as uow:
            await uow.catalogue_positions.replace(position_id, position, expired_before=Instant.now() - RETENTION)
            await uow.commit()
