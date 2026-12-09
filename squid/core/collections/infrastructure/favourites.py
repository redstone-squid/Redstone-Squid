"""PostgreSQL storage for account favourites."""

from collections.abc import Callable, Sequence

from sqlalchemy import Select, delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from squid.core.accounts.models import Account
from squid.core.builds.domain import BuildStatus
from squid.core.builds.models import Build
from squid.core.collections.models import BuildFavourite
from squid.core.errors import NotFoundError
from squid.core.pagination import Page, PageSelector
from squid.core.persistence.paging import KeysetOrder


class PostgresFavouriteRepository:
    def __init__(self, active_session: Callable[[], AsyncSession]):
        self._active_session = active_session

    async def save(self, owner: int, build_id: int) -> None:
        session = self._active_session()
        # Share locks allow concurrent saves while serializing with account deletion and merge.
        account = select(Account.id).where(Account.id == owner, Account.deleted_at.is_(None)).with_for_update(read=True)
        build = (
            select(Build.id)
            .where(Build.id == build_id, Build.submission_status == BuildStatus.APPROVED)
            .with_for_update(read=True)
        )
        if await session.scalar(account) is None or await session.scalar(build) is None:
            raise NotFoundError
        await session.execute(
            insert(BuildFavourite).values(account_id=owner, build_id=build_id).on_conflict_do_nothing()
        )

    async def remove(self, owner: int, build_id: int) -> None:
        await self._active_session().execute(
            delete(BuildFavourite).where(BuildFavourite.account_id == owner, BuildFavourite.build_id == build_id)
        )

    @staticmethod
    def _visible(owner: int) -> Select[int]:
        return (
            select(BuildFavourite.build_id)
            .join(Build, Build.id == BuildFavourite.build_id)
            .where(BuildFavourite.account_id == owner, Build.submission_status == BuildStatus.APPROVED)
        )

    async def matching(self, owner: int, build_ids: Sequence[int]) -> tuple[int, ...]:
        rows = await self._active_session().scalars(self._visible(owner).where(BuildFavourite.build_id.in_(build_ids)))
        return tuple(sorted(rows))

    async def page(self, owner: int, selector: PageSelector, page_size: int) -> Page[int]:
        session = self._active_session()
        visible = self._visible(owner)
        total = await session.scalar(select(func.count()).select_from(visible.subquery()))
        order = KeysetOrder("favourites_newest", BuildFavourite.created_at, BuildFavourite.build_id, descending=True)
        return await order.page(session, visible, selector, page_size=page_size, total=total or 0)
