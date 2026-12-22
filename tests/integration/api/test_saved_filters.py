from dataclasses import replace
from functools import partial
from types import SimpleNamespace

import httpx
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from squid.api.security import UNBOUNDED, Caller
from squid.api.v1.accounts import router
from squid.bootstrap.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.accounts.models import Account
from squid.core.collections.saved_filters import SavedFilterService
from tests.support.database import TEST_WORKER
from tests.support.litestar import asgi_transport, route_app
from tests.unit.api.fakes import build_application


async def test_saved_filters_keep_one_default_through_edits_and_a_merge(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with migrated_session_factory.begin() as session:
        owner, other = Account(), Account()
        session.add_all([owner, other])
    factory = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER, verification_code_pepper="test")

    def client(account: Account) -> httpx.AsyncClient:
        caller = Caller(kind="account", subject=str(account.id), account_id=account.id, nodes=UNBOUNDED)
        app = route_app([router], overrides={}, caller=caller)
        service = SavedFilterService(factory, actor=caller.context().effective)
        runtime_app = replace(build_application(), saved_filters=service)
        app.state.runtime = SimpleNamespace(open=lambda context: runtime_app)
        return httpx.AsyncClient(transport=asgi_transport(app), base_url="http://test")

    path = "/accounts/me/saved-filters"

    async def saved(http: httpx.AsyncClient) -> dict[str, tuple[str, bool]]:
        return {row["name"]: (row["query"], row["is_default"]) for row in (await http.get(path)).json()}

    async def save(http: httpx.AsyncClient, name: str, query: str, *, is_default: bool) -> str:
        body = {"listing": "builds", "name": name, "query": query, "is_default": is_default}
        result = await http.post(path, json=body)
        assert result.status_code == 201, result.text
        return result.json()["id"]

    async with client(owner) as mine, client(other) as theirs:
        doors = await save(mine, "Doors", "kind=door", is_default=True)
        small = await save(mine, "Small", "width_max=3", is_default=True)
        assert await save(mine, "Doors", "kind=door&width_max=5", is_default=False) == doors
        assert await saved(mine) == {"Doors": ("kind=door&width_max=5", False), "Small": ("width_max=3", True)}

        assert (await mine.put(f"{path}/{small}", json={"name": "Doors", "is_default": True})).status_code == 409
        assert (await theirs.put(f"{path}/{small}", json={"name": "Mine", "is_default": True})).status_code == 404
        assert (await theirs.delete(f"{path}/{small}")).status_code == 204
        assert (await mine.put(f"{path}/{doors}", json={"name": "Doors", "is_default": True})).status_code == 200

        await save(theirs, "Doors", "kind=door&edition=Bedrock", is_default=False)
        await save(theirs, "Extenders", "kind=extender", is_default=True)
        async with factory() as uow:
            await uow.accounts.merge(surviving_account_id=owner.id, absorbed_account_id=other.id)
            await uow.commit()
        assert await saved(mine) == {
            "Doors": ("kind=door&width_max=5", True),
            "Extenders": ("kind=extender", False),
            "Small": ("width_max=3", False),
        }
        assert (await mine.delete(f"{path}/{small}")).status_code == 204
        assert set(await saved(mine)) == {"Doors", "Extenders"}
