from dataclasses import replace
from functools import partial
from types import SimpleNamespace
from uuid import UUID

import anyio
import httpx
import pytest
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from whenever import Instant

from squid.api import security
from squid.api.security import UNBOUNDED, Caller
from squid.api.v1.accounts import router as accounts_router
from squid.api.v1.collections import router
from squid.bootstrap.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.accounts.models import Account
from squid.core.actors import AnonymousActor
from squid.core.builds.domain import BuildStatus
from squid.core.builds.domain.models import BuildKind
from squid.core.builds.models import Door
from squid.core.collections.models import Collection, CollectionEntry
from squid.core.collections.service import CollectionService
from squid.core.errors import NotFoundError
from squid.core.records.application import RecordComputationService
from squid.core.tags.domain import TagAuthority, TagModerationStatus, TagSemanticKind, TagValueType
from squid.core.tags.models import TagDefinition
from tests.support.build_edits import build_edit_session
from tests.support.creator_credits import creator_of
from tests.support.database import TEST_WORKER
from tests.support.litestar import asgi_transport, route_app
from tests.unit.api.fakes import build_application


async def test_collection_creation_requires_a_live_owner(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with migrated_session_factory.begin() as session:
        deleted = Account(deleted_at=Instant.now())
        session.add(deleted)
    async with SqlAlchemyUnitOfWork(migrated_session_factory, TEST_WORKER) as uow:
        with pytest.raises(NotFoundError):
            await uow.collections.lock_owner_and_count(deleted.id)


async def test_mixed_collection_through_rest(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    sessions = migrated_session_factory
    async with build_edit_session(sessions) as session:
        owner = Account()
        session.add(owner)
        await session.flush()
        await creator_of(session, owner.id)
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
    factory = partial(SqlAlchemyUnitOfWork, sessions, TEST_WORKER)
    await RecordComputationService(
        uow_factory=factory, actor=AnonymousActor(), compute_limiter=anyio.CapacityLimiter(1)
    ).rebuild(kinds=(BuildKind.DOOR,))
    async with factory() as uow:
        record = (await uow.record_queries.list_published_records(page_size=1)).items[0].record

    application = build_application()

    def client_for(caller: Caller) -> httpx.AsyncClient:
        app = route_app([router, accounts_router], overrides={}, caller=caller)
        app.state.runtime = SimpleNamespace(
            open=lambda context: replace(application, collections=CollectionService(factory, actor=context.effective))
        )
        return httpx.AsyncClient(transport=asgi_transport(app), base_url="http://test")

    owner_caller = Caller(kind="account", subject="owner", account_id=owner.id, nodes=UNBOUNDED)
    async with client_for(owner_caller) as client, client_for(security.ANONYMOUS) as visitor:
        created = await client.post("/collections", json={"title": "Examples"})
        assert created.status_code == 201, created.text
        assert created.json()["visibility"] == "private"
        path = f"/collections/{created.json()['id']}"
        discovery_path = f"/accounts/{owner.public_account_id}/collections"
        assert (await client.get("/collections")).json()["items"][0]["id"] == created.json()["id"]
        targets = [
            ("build", door.id),
            ("record", record.record_id),
            ("creator", str(owner.public_account_id)),
            ("tag", tag.id),
        ]
        for kind, key in targets:
            added = await client.post(f"{path}/entries", json={"target": {"kind": kind, "id": key}, "note": kind})
            assert added.status_code == 200, added.text
        detail = (await client.get(path)).json()
        assert [e["target"] for e in detail["entries"]] == [{"kind": k, "id": v} for k, v in targets]
        assert [h["build_id"] for h in detail["entries"][1]["card"]["holders"]] == [door.id]
        duplicate = await client.post(f"{path}/entries", json={"target": {"kind": "build", "id": door.id}})
        assert duplicate.status_code == 409
        listing = (await client.get("/collections", params={"build_id": door.id})).json()
        assert listing["items"][0]["entry_id"] == detail["entries"][0]["id"]
        assert listing["items"][0]["entry_count"] == 4
        assert detail["entries"][0]["card"]["id"] == door.id
        assert detail["entries"][1]["card"]["slug"]
        assert detail["entries"][3]["card"]["slug"] == "woven"
        first, _, _, last = [e["id"] for e in detail["entries"]]
        moved = await client.put(f"{path}/entries/{last}/position", json={"before_entry_id": first})
        assert [e["note"] for e in moved.json()["entries"]] == ["tag", "build", "record", "creator"]
        stale = await client.put(
            f"{path}/entries/{first}/note", json={"note": "changed"}, headers={"If-Match": created.headers["etag"]}
        )
        assert stale.status_code == 412
        assert (await visitor.get(path)).status_code == 404
        assert (await visitor.get(discovery_path)).json()["items"] == []

        unlisted = await client.put(path, json={"title": "Examples", "visibility": "unlisted"})
        assert unlisted.status_code == 200, unlisted.text
        assert (await visitor.get(path)).json()["visibility"] == "unlisted"
        assert (await visitor.get(discovery_path)).json()["items"] == []

        published = await client.put(path, json={"title": "Examples", "visibility": "public"})
        assert published.status_code == 200, published.text
        listing = await visitor.get(discovery_path)
        assert listing.status_code == 200, listing.text
        assert listing.json()["items"] == [
            {key: value for key, value in published.json().items() if key not in {"entries", "owned"}}
        ]
        assert (await visitor.get(discovery_path, params={"offset": 1})).json()["items"] == []

        unshared = await client.put(path, json={"title": "Examples", "visibility": "private"})
        assert unshared.status_code == 200, unshared.text
        assert (await visitor.get(path)).status_code == 404
        assert (await visitor.get(discovery_path)).json()["items"] == []

        published = await client.put(path, json={"title": "Examples", "visibility": "public"})
        assert published.status_code == 200, published.text
        async with sessions.begin() as session:
            (await creator_of(session, owner.id)).hidden = True
        assert (await visitor.get(discovery_path)).json()["items"] == []
        shared = (await visitor.get(path)).json()
        assert all(entry["target"] for entry in shared["entries"])
        assert len(shared["entries"]) == 3
        assert shared["owned"] is False
        before = await client.get(path)
        private_detail = before.json()
        assert private_detail["entries"][-1]["target"] is None
        # A hidden profile hides the owner, but its owner can still tell the collection is theirs.
        assert private_detail["owner"] is None
        assert private_detail["owned"] is True

        async with sessions.begin() as session:
            await session.execute(delete(TagDefinition).where(TagDefinition.id == tag.id))
        after = await client.get(path)
        assert before.headers["etag"] != after.headers["etag"]
        assert len(after.json()["entries"]) == len(before.json()["entries"]) - 1
        stale = await client.put(
            f"{path}/entries/{first}/note", json={"note": "old view"}, headers={"If-Match": before.headers["etag"]}
        )
        assert stale.status_code == 412
        removed = await client.delete(f"{path}/entries/{first}", headers={"If-Match": after.headers["etag"]})
        assert removed.status_code == 200
        assert removed.json()["revision"] == after.json()["revision"] + 1
        assert (await client.get(path)).headers["etag"] == removed.headers["etag"]

        invalid = await client.post(
            "/collections", json={"title": "Missing", "first_entry": {"target": {"kind": "build", "id": 2**62}}}
        )
        assert invalid.status_code == 404
        assert (await client.get("/collections")).json()["total"] == 1
        new = await client.post(
            "/collections",
            json={
                "title": "One",
                "description": "An example.",
                "first_entry": {"target": {"kind": "build", "id": door.id}},
            },
        )
        assert new.status_code == 201
        assert new.json()["entry_count"] == 1
        assert new.json()["description"] == "An example."
        latest = (await client.get("/collections", params={"page_size": 1})).json()
        assert latest["total"] == 2
        assert latest["items"][0]["id"] == new.json()["id"]
        next_page = (
            await client.get("/collections", params={"page_size": 1, "cursor": latest["next"]["cursor"]})
        ).json()
        assert next_page["items"][0]["id"] == created.json()["id"]

        # Existing collections can contain duplicate targets from before the write limit.
        async with sessions.begin() as session:
            session.add_all(Collection(owner_account_id=owner.id, title="Existing") for _ in range(198))
            session.add_all(
                CollectionEntry(collection_id=UUID(new.json()["id"]), position=position, build_id=door.id)
                for position in range(1, 500)
            )
        limit = await client.post("/collections", json={"title": "Overflow"})
        assert limit.status_code == 409
        assert limit.json()["code"] == "COLLECTION_LIMIT"
        entry_limit = await client.post(
            f"/collections/{new.json()['id']}/entries", json={"target": {"kind": "record", "id": record.record_id}}
        )
        assert entry_limit.status_code == 409
        assert entry_limit.json()["code"] == "COLLECTION_ENTRY_LIMIT"
