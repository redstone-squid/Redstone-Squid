"""Named catalogue filters an account keeps, one of which may open each listing."""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Annotated, Protocol
from uuid import UUID

from pydantic import BaseModel, StringConstraints

from squid.core.actors import Actor
from squid.core.collections.listing_filters import ListingFilter
from squid.core.collections.models import CatalogueListing, SavedFilter
from squid.core.errors import ConflictError, NotFoundError
from squid.core.i18n import tr
from squid.core.unit_of_work import UnitOfWork, UnitOfWorkFactory

type FilterName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]


class SavedFilterCreate(BaseModel):
    name: FilterName
    filter: ListingFilter
    is_default: bool = False


class SavedFilterUpdate(BaseModel):
    name: FilterName
    is_default: bool


@dataclass(frozen=True)
class SavedFilterDetail:
    id: UUID
    name: str
    filter: ListingFilter
    is_default: bool

    @classmethod
    def of(cls, row: SavedFilter) -> SavedFilterDetail:
        return cls(row.id, row.name, row.filter, row.is_default)


class SavedFilterRepository(Protocol):
    async def list(self, owner: int) -> Sequence[SavedFilter]: ...
    async def lock(self, owner: int) -> Sequence[SavedFilter]:
        """Return the owner's filters, holding off other changes to them until commit."""
        ...

    async def clear_default(self, owner: int, listing: CatalogueListing) -> None: ...
    def add(self, row: SavedFilter) -> None: ...
    async def remove(self, owner: int, filter_id: UUID) -> None: ...


class SavedFilterUnitOfWork(UnitOfWork, Protocol):
    @property
    def saved_filters(self) -> SavedFilterRepository: ...


class SavedFilterService:
    def __init__(self, uow_factory: UnitOfWorkFactory[SavedFilterUnitOfWork], *, actor: Actor):
        self._actor = actor
        self._uow_factory = uow_factory

    async def list(self) -> tuple[SavedFilterDetail, ...]:
        """Return the caller's filters for both listings, by name."""
        async with self._uow_factory() as uow:
            return tuple(SavedFilterDetail.of(row) for row in await uow.saved_filters.list(self._owner))

    async def save(self, request: SavedFilterCreate) -> SavedFilterDetail:
        """Save a filter, replacing the listing's filter of the same name."""
        request.filter.criteria()  # Refuse an opening no listing could read.
        listing = CatalogueListing(request.filter.listing)
        async with self._uow_factory() as uow:
            rows = await uow.saved_filters.lock(self._owner)
            row = next((row for row in rows if (row.listing, row.name) == (listing, request.name)), None)
            if row is None and len(rows) >= 50:
                raise ConflictError(tr(t"saved-filter-limit = You can have up to 50 saved filters."))
            if request.is_default:
                await uow.saved_filters.clear_default(self._owner, listing)
            if row is None:
                row = SavedFilter(account_id=self._owner, listing=listing, name=request.name, filter=request.filter)
                uow.saved_filters.add(row)
            row.filter = request.filter
            row.is_default = request.is_default
            result = SavedFilterDetail.of(row)
            await uow.commit()
            return result

    async def update(self, filter_id: UUID, request: SavedFilterUpdate) -> SavedFilterDetail:
        """Rename a filter and choose whether it opens its listing."""
        async with self._uow_factory() as uow:
            rows = await uow.saved_filters.lock(self._owner)
            row = next((row for row in rows if row.id == filter_id), None)
            if row is None:
                raise NotFoundError
            if any(o is not row and (o.listing, o.name) == (row.listing, request.name) for o in rows):
                raise ConflictError(tr(t"saved-filter-name-taken = You already have a saved filter with this name."))
            if request.is_default:
                await uow.saved_filters.clear_default(self._owner, row.listing)
            row.name = request.name
            row.is_default = request.is_default
            result = SavedFilterDetail.of(row)
            await uow.commit()
            return result

    async def remove(self, filter_id: UUID) -> None:
        async with self._uow_factory() as uow:
            await uow.saved_filters.remove(self._owner, filter_id)
            await uow.commit()

    @property
    def _owner(self) -> int:
        return self._actor.require_account_id()
