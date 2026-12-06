from dataclasses import replace
from functools import partial
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from squid.api import security
from squid.api.security import UNBOUNDED, Caller
from squid.api.v1.collections import router
from squid.bootstrap.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.accounts.models import Account, AccountProfile
from squid.core.actors import ActingContext, AnonymousActor
from squid.core.builds.domain import BuildStatus
from squid.core.builds.models import Door
from squid.core.collections.service import CollectionService
from squid.core.records.application import RecordComputationService
from squid.core.records.domain import BuildKind
from squid.core.tags.domain import TagAuthority, TagModerationStatus, TagSemanticKind, TagValueType
from squid.core.tags.models import TagDefinition
from tests.support.build_edits import build_edit_session
from tests.support.litestar import asgi_transport, route_app
from tests.unit.api.fakes import build_application


async def test_mixed_collection_through_rest(
    migrated_session_factory: async_sessionmaker[AsyncSession], monkeypatch: pytest.MonkeyPatch
) -> None:
    sessions = migrated_session_factory
    async with build_edit_session(sessions) as session:
        owner = Account()
        session.add(owner)
        await session.flush()
        door = Door(
            submitter_account_id=owner.id,
            submission_status=BuildStatus.APPROVED,
            orientation="Door",
            door_width=2,
            door_height=2,
            width=4,
            height=4,
            depth=2,
        )
        tag = TagDefinition(
            stable_key="woven",
            display_name="Woven",
            authority=TagAuthority.OFFICIAL,
            semantic_kind=TagSemanticKind.PATTERN,
            value_type=TagValueType.NONE,
            moderation_status=TagModerationStatus.APPROVED,
        )
        session.add_all([door, tag])
    factory = partial(SqlAlchemyUnitOfWork, sessions)
    await RecordComputationService(uow_factory=factory).rebuild(
        kinds=(BuildKind.DOOR,), context=ActingContext.direct(AnonymousActor())
    )
    async with factory() as uow:
        record = (await uow.record_queries.list_published_records(page_size=1)).items[0]
    application = replace(build_application(), collections=CollectionService(factory))
    app = route_app([router], overrides={})
    app.state.runtime = SimpleNamespace(services=application)
    who = AsyncMock(return_value=Caller(kind="account", subject="owner", account_id=owner.id, nodes=UNBOUNDED))
    monkeypatch.setattr(security, "authenticated_caller", who)
    async with httpx.AsyncClient(transport=asgi_transport(app), base_url="http://test") as client:
        created = await client.post("/collections", json={"title": "Examples"})
        assert created.status_code == 201, created.text
        path = f"/collections/{created.json()['id']}"
        assert (await client.get("/collections")).json()[0]["id"] == created.json()["id"]
        targets = [
            ("build", door.id),
            ("record", record.title_id),
            ("creator", str(owner.public_account_id)),
            ("tag", tag.id),
        ]
        for kind, key in targets:
            added = await client.post(f"{path}/entries", json={"target": {"kind": kind, "id": key}, "note": kind})
            assert added.status_code == 200, added.text
        detail = (await client.get(path)).json()
        assert [e["target"] for e in detail["entries"]] == [{"kind": k, "id": v} for k, v in targets]
        assert detail["entries"][1]["holder_build_ids"] == [door.id]
        first, _, _, last = [e["id"] for e in detail["entries"]]
        moved = await client.put(f"{path}/entries/{last}/position", json={"before_entry_id": first})
        assert [e["note"] for e in moved.json()["entries"]] == ["tag", "build", "record", "creator"]
        stale = await client.put(
            f"{path}/entries/{first}/note", json={"note": "changed"}, headers={"If-Match": created.headers["etag"]}
        )
        assert stale.status_code == 412
        who.return_value = security.ANONYMOUS
        assert (await client.get(path)).status_code == 404
        who.return_value = Caller(kind="account", subject="owner", account_id=owner.id, nodes=UNBOUNDED)
        assert (await client.put(path, json={"title": "Examples", "public": True})).status_code == 200
        async with sessions.begin() as session:
            session.add(AccountProfile(account_id=owner.id, hidden=True))
        who.return_value = security.ANONYMOUS
        shared = (await client.get(path)).json()["entries"]
        assert shared[-1]["target"] is None
        assert shared[-1]["title"] is None
