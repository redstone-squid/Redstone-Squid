"""PostgreSQL storage for saved catalogue filters."""

from collections.abc import Callable, Sequence
from uuid import UUID

from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from squid.core.accounts.models import Account
from squid.core.collections.models import CatalogueListing, SavedFilter
from squid.core.errors import NotFoundError


class PostgresSavedFilterRepository:
    def __init__(self, active_session: Callable[[], AsyncSession]):
        self._active_session = active_session

    async def list(self, owner: int) -> Sequence[SavedFilter]:
        rows = await self._active_session().scalars(
            select(SavedFilter).where(SavedFilter.account_id == owner).order_by(SavedFilter.name, SavedFilter.id)
        )
        return rows.all()

    async def lock(self, owner: int) -> Sequence[SavedFilter]:
        # The account row also serializes with account deletion and merge.
        account = select(Account.id).where(Account.id == owner, Account.deleted_at.is_(None)).with_for_update()
        if await self._active_session().scalar(account) is None:
            raise NotFoundError
        return await self.list(owner)

    async def clear_default(self, owner: int, listing: CatalogueListing) -> None:
        await self._active_session().execute(
            update(SavedFilter)
            .where(SavedFilter.account_id == owner, SavedFilter.listing == listing, SavedFilter.is_default)
            .values(is_default=False)
        )

    def add(self, row: SavedFilter) -> None:
        self._active_session().add(row)

    async def remove(self, owner: int, filter_id: UUID) -> None:
        await self._active_session().execute(
            delete(SavedFilter).where(SavedFilter.account_id == owner, SavedFilter.id == filter_id)
        )
