from dataclasses import replace
from functools import partial
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from squid.api.security import UNBOUNDED, Caller
from squid.api.v1.accounts import router
from squid.bootstrap.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.accounts.models import Account
from squid.core.builds.application.queries import BuildQueryService
from squid.core.builds.domain import BuildStatus
from squid.core.builds.models import Utility
from squid.core.collections.favourites import FavouriteService
from tests.support.build_edits import build_edit_session
from tests.support.database import TEST_WORKER
from tests.support.litestar import asgi_transport, route_app
from tests.unit.api.fakes import build_application


async def test_private_favourites_through_rest(migrated_session_factory: async_sessionmaker[AsyncSession]) -> None:
    sessions = migrated_session_factory
    async with build_edit_session(sessions) as session:
        owner, other = Account(), Account()
        session.add_all([owner, other])
        await session.flush()
        older, newer, hidden = [
            Utility(submitter_account_id=owner.id, submission_status=status)
            for status in (BuildStatus.APPROVED, BuildStatus.APPROVED, BuildStatus.PENDING)
        ]
        session.add_all([older, newer, hidden])

    factory = partial(SqlAlchemyUnitOfWork, sessions, TEST_WORKER)
    base = build_application()

    def client(account: Account) -> httpx.AsyncClient:
        caller = Caller(kind="account", subject=str(account.id), account_id=account.id, nodes=UNBOUNDED)
        app = route_app([router], overrides={}, caller=caller)
        actor = caller.context().effective
        queries = BuildQueryService(Mock(), base.permissions, uow_factory=factory, actor=actor)
        runtime_app = replace(base, favourites=FavouriteService(factory, queries, actor=actor))
        app.state.runtime = SimpleNamespace(open=lambda context: runtime_app)
        return httpx.AsyncClient(transport=asgi_transport(app), base_url="http://test")

    path = "/accounts/me/favourites"
    async with client(owner) as mine, client(other) as theirs:
        for build in (older, newer, older):
            result = await mine.put(f"{path}/{build.id}")
            assert result.status_code == 204, result.text
        assert (await mine.put(f"{path}/{hidden.id}")).status_code == 404
        page = (await mine.get(path, params={"page_size": 1})).json()
        assert page["total"] == 2
        assert [item["id"] for item in page["items"]] == [newer.id]
        following = (await mine.get(path, params={"page_size": 1, "cursor": page["next"]["cursor"]})).json()
        assert [item["id"] for item in following["items"]] == [older.id]
        assert (await theirs.get(path)).json()["items"] == []
        batch = {"build_ids": [older.id, newer.id, hidden.id]}
        assert (await mine.get(f"{path}/matching", params={"build_ids": 2**63})).status_code == 422
        assert (await mine.get(f"{path}/matching", params=batch)).json() == sorted([older.id, newer.id])
        assert (await theirs.get(f"{path}/matching", params=batch)).json() == []
        async with build_edit_session(sessions) as session:
            withdrawn = await session.get_one(Utility, newer.id)
            withdrawn.submission_status = BuildStatus.PENDING
        assert (await mine.get(path, params={"page_size": 1})).json()["total"] == 1
        assert (await mine.get(f"{path}/matching", params=batch)).json() == [older.id]
        for _ in range(2):
            assert (await mine.delete(f"{path}/{newer.id}")).status_code == 204
