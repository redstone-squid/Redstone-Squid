from dataclasses import replace
from functools import partial
from types import SimpleNamespace

import httpx
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from squid.api.security import UNBOUNDED, Caller
from squid.api.v1.accounts import router
from squid.bootstrap.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.accounts.models import Account
from squid.core.builds.application.queries import BuildListSort
from squid.core.builds.domain import BuildStatus
from squid.core.builds.domain.models import BuildKind
from squid.core.builds.models import Door
from squid.core.collections.listing_filters import BuildsFilter
from squid.core.collections.saved_filters import SavedFilterService
from squid.core.creators.models import Creator
from squid.core.pagination import FIRST_PAGE
from tests.support.build_edits import build_edit_session
from tests.support.database import TEST_WORKER
from tests.support.litestar import asgi_transport, route_app
from tests.unit.api.fakes import build_application


async def test_saved_filters_keep_one_default_through_edits_and_a_merge(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with migrated_session_factory.begin() as session:
        owner, other = Account(), Account()
        session.add_all([owner, other])
        await session.flush()
        session.add_all([Creator.for_account(owner), Creator.for_account(other)])
    factory = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER, verification_code_pepper="test")

    def client(account: Account) -> httpx.AsyncClient:
        caller = Caller(kind="account", subject=str(account.id), account_id=account.id, nodes=UNBOUNDED)
        app = route_app([router], overrides={}, caller=caller)
        service = SavedFilterService(factory, actor=caller.context().effective)
        runtime_app = replace(build_application(), saved_filters=service)
        app.state.runtime = SimpleNamespace(open=lambda context: runtime_app)
        return httpx.AsyncClient(transport=asgi_transport(app), base_url="http://test")

    path = "/accounts/me/saved-filters"

    async def saved(http: httpx.AsyncClient) -> dict[str, tuple[str | None, bool]]:
        rows = (await http.get(path)).json()
        return {row["name"]: (row["filter"]["version"], row["is_default"]) for row in rows}

    async def save(http: httpx.AsyncClient, name: str, version: str, *, is_default: bool) -> str:
        body = {"name": name, "is_default": is_default, "filter": {"listing": "builds", "version": version}}
        result = await http.post(path, json=body)
        assert result.status_code == 201, result.text
        return result.json()["id"]

    async with client(owner) as mine, client(other) as theirs:
        doors = await save(mine, "Doors", "1.21.1", is_default=True)
        small = await save(mine, "Small", "1.21.3", is_default=True)
        assert await save(mine, "Doors", "1.21.2", is_default=False) == doors
        assert await saved(mine) == {"Doors": ("1.21.2", False), "Small": ("1.21.3", True)}

        unreadable = {"name": "Typo", "filter": {"listing": "builds", "opening": "banana"}}
        assert (await mine.post(path, json=unreadable)).status_code == 400
        assert (await mine.put(f"{path}/{small}", json={"name": "Doors", "is_default": True})).status_code == 409
        assert (await theirs.put(f"{path}/{small}", json={"name": "Mine", "is_default": True})).status_code == 404
        assert (await theirs.delete(f"{path}/{small}")).status_code == 204
        assert (await mine.put(f"{path}/{doors}", json={"name": "Doors", "is_default": True})).status_code == 200

        await save(theirs, "Doors", "1.21.4", is_default=False)
        await save(theirs, "Extenders", "1.21.5", is_default=True)
        async with factory() as uow:
            await uow.accounts.merge(surviving_account_id=owner.id, absorbed_account_id=other.id)
            await uow.commit()
        assert await saved(mine) == {
            "Doors": ("1.21.2", True),
            "Extenders": ("1.21.5", False),
            "Small": ("1.21.3", False),
        }
        assert (await mine.delete(f"{path}/{small}")).status_code == 204
        assert set(await saved(mine)) == {"Doors", "Extenders"}


async def test_discord_rows_match_the_website_listing(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with build_edit_session(migrated_session_factory) as session:
        owner = Account()
        session.add(owner)
        await session.flush()
        for size, volume_depth in ((3, 9), (3, 2), (4, 1)):
            session.add(
                Door(
                    submitter_account_id=owner.id,
                    submission_status=BuildStatus.APPROVED,
                    orientation="Door",
                    door_width=size,
                    door_height=size,
                    width=5,
                    height=5,
                    depth=volume_depth,
                )
            )
    chosen = BuildsFilter(kind=BuildKind.DOOR, opening="3x3", sort=BuildListSort.SMALLEST_VOLUME)
    async with SqlAlchemyUnitOfWork(migrated_session_factory, TEST_WORKER) as uow:
        approved = frozenset({BuildStatus.APPROVED})
        page = await uow.build_queries.list_summaries(
            statuses=approved, filters=chosen.criteria(), sort=chosen.sort, page_size=10
        )
        rows = await uow.build_queries.list_catalogue_rows(
            statuses=approved, filters=chosen.criteria(), sort=chosen.sort, selector=FIRST_PAGE, page_size=10
        )
    assert [row.dimensions.depth for row in rows.items] == [2, 9]
    assert [row.id for row in rows.items] == [summary.id for summary in page.items]
    assert rows.total == page.total == 2
