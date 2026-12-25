"""Review a showcase proposal through the HTTP routes and the persisted edit workflow."""

from dataclasses import replace
from functools import partial
from types import SimpleNamespace

import httpx
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from squid.api.security import UNBOUNDED, Caller
from squid.api.v1.tags import router
from squid.bootstrap.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.accounts.domain import PrivacyNoticeReceipt
from squid.core.actors import ActingContext, UserActor
from squid.core.builds.application.tag_review import TagReview
from squid.core.pagination import PageSelector
from squid.core.permissions.application.services import PermissionService
from squid.core.tags.application import TagService
from squid.core.tags.application.edits import (
    ALIAS_EDIT,
    MODERATION_EDIT,
    PROPOSAL_EDIT,
    TagAliasEdit,
    TagModerationEdit,
    TagProposalEdit,
)
from squid.core.tags.domain import TagAuthority, TagModerationStatus, TagSemanticKind, TagValueType
from squid.core.tags.models import TagDefinition
from tests.support.database import TEST_WORKER, edit_executor
from tests.support.litestar import asgi_transport, route_app
from tests.unit.api.fakes import build_application


async def test_tag_review_and_restriction_alias(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    factory = partial(
        SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER, verification_code_pepper="test-pepper"
    )
    async with factory() as uow:
        account = await uow.accounts.create(consent=PrivacyNoticeReceipt.grant_current())
        await uow.commit()
    async with migrated_session_factory.begin() as session:
        restriction = TagDefinition(
            stable_key="official_hip",
            display_name="Hip",
            semantic_kind=TagSemanticKind.RESTRICTION,
            restriction_type="miscellaneous",
            moderation_status=TagModerationStatus.APPROVED,
            authority=TagAuthority.OFFICIAL,
            value_type=TagValueType.NONE,
        )
        session.add(restriction)
    permissions = PermissionService(uow_factory=factory)
    edits = edit_executor(
        factory,
        {
            PROPOSAL_EDIT: TagProposalEdit(),
            MODERATION_EDIT: TagModerationEdit(permissions),
            ALIAS_EDIT: TagAliasEdit(permissions),
        },
    )
    context = ActingContext.direct(UserActor(account_id=account.id, is_bot_owner=True))
    caller = Caller(kind="account", subject="reviewer", account_id=account.id, nodes=UNBOUNDED, acting_context=context)
    app = route_app([router], overrides={}, caller=caller)
    application = build_application()
    app.state.runtime = SimpleNamespace(
        open=lambda context: replace(
            application,
            tags=TagService(uow_factory=factory),
            tag_review=TagReview(
                factory,
                TagService(uow_factory=factory),
                edits(actor=context.effective),
                permissions,
                actor=context.effective,
            ),
            edits=edits(actor=context.effective),
            permissions=permissions,
        )
    )
    async with httpx.AsyncClient(transport=asgi_transport(app), base_url="http://test") as client:
        first = await client.post(
            "/tags/proposals", json={"name": "First", "edition": "Bedrock", "value_type": "numeric"}
        )
        second = await client.post("/tags/proposals", json={"name": "Second", "value_type": "text"})
        assert first.status_code == second.status_code == 201
        item, other = first.json(), second.json()
        queue = await client.get("/tags/proposals", params={"page_size": 1})
        assert queue.status_code == 200
        assert queue.json()["total"] == 2
        assert queue.json()["items"][0]["id"] == item["id"]
        assert queue.json()["items"][0]["proposer"] == {
            "name": None,
            "account_id": str(account.public_account_id),
        }
        assert queue.json()["items"][0]["edition"] == "Bedrock"
        base = f"/tags/proposals/{item['id']}"
        approved = await client.post(f"{base}/approve", json={"revision": item["revision"]})
        assert approved.status_code == 200
        stale = await client.post(f"{base}/archive", json={"revision": item["revision"]})
        assert stale.status_code == 412
        rejected = await client.post(f"/tags/proposals/{other['id']}/reject", json={"revision": other["revision"]})
        assert rejected.status_code == 200
        assert (await client.get("/tags/proposals", params={"status": "rejected"})).json()["items"][0]["id"] == other[
            "id"
        ]
        published = (await client.get("/tags", params={"q": "First"})).json()
        assert published["total"] == 1
        assert published["items"][0]["edition"] == "Bedrock"
        assert published["items"][0]["query_name"] == "first"
        assert (await client.post(f"{base}/archive", json={"revision": approved.json()["revision"]})).status_code == 200
        assert (await client.get("/tags", params={"q": "First"})).json()["total"] == 0
        async with factory() as uow:
            history = await uow.review_archive.page(
                "tags", PageSelector(), 20, viewer=None, all_builds=True, waiting=False, item=None
            )
        assert [(record.outcome, record.subject) for record in history.items] == [
            ("archived", "First"),
            ("rejected", "Second"),
            ("approved", "First"),
        ]
        alias = await client.post(
            f"/tags/{restriction.id}/aliases", json={"revision": restriction.revision, "alias": "Alternate"}
        )
        assert alias.status_code == 201
        result = (await client.get("/tags", params={"q": "alt"})).json()
        assert result["items"][0]["aliases"] == ["Alternate"]
