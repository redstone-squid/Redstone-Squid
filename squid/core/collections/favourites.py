"""Private bookmarks for published builds."""

from collections.abc import Sequence
from typing import Protocol

from squid.core.actors import Actor
from squid.core.builds.application.queries import BuildQueryService, PublicBuildSummary
from squid.core.pagination import Page, PageSelector
from squid.core.unit_of_work import UnitOfWork, UnitOfWorkFactory


class FavouriteRepository(Protocol):
    async def save(self, owner: int, build_id: int) -> None: ...
    async def remove(self, owner: int, build_id: int) -> None: ...
    async def matching(self, owner: int, build_ids: Sequence[int]) -> tuple[int, ...]: ...
    async def page(self, owner: int, selector: PageSelector, page_size: int) -> Page[int]: ...


class FavouriteUnitOfWork(UnitOfWork, Protocol):
    @property
    def favourites(self) -> FavouriteRepository: ...


class FavouriteService:
    def __init__(self, uow_factory: UnitOfWorkFactory[FavouriteUnitOfWork], builds: BuildQueryService, *, actor: Actor):
        self._builds = builds
        self._actor = actor
        self._uow_factory = uow_factory

    async def save(self, build_id: int) -> None:
        async with self._uow_factory() as uow:
            await uow.favourites.save(self._actor.require_account_id(), build_id)
            await uow.commit()

    async def remove(self, build_id: int) -> None:
        async with self._uow_factory() as uow:
            await uow.favourites.remove(self._actor.require_account_id(), build_id)
            await uow.commit()

    async def matching(self, build_ids: Sequence[int]) -> tuple[int, ...]:
        async with self._uow_factory() as uow:
            return await uow.favourites.matching(self._actor.require_account_id(), build_ids)

    async def page(self, selector: PageSelector, page_size: int) -> Page[PublicBuildSummary]:
        async with self._uow_factory() as uow:
            ids = await uow.favourites.page(self._actor.require_account_id(), selector, page_size)
        builds = await self._builds.get_public_summaries(ids.items)
        return Page(tuple(builds), ids.total, ids.next, ids.prev)
