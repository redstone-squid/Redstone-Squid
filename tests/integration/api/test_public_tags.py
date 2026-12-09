"""Read public tag definitions through the API and PostgreSQL repository."""

from dataclasses import replace
from functools import partial
from types import SimpleNamespace

import httpx
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from squid.api.v1.tags import router
from squid.bootstrap.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.tags.application import TagService
from squid.core.tags.domain import TagAuthority, TagModerationStatus, TagSemanticKind, TagValueType
from squid.core.tags.models import TagApplicability, TagDefinition, TagRelation
from tests.support.database import TEST_WORKER
from tests.support.litestar import asgi_transport, route_app
from tests.unit.api.fakes import build_application


async def test_restriction_listing_loads_applicability_for_both_tiers(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with migrated_session_factory.begin() as session:
        broader, narrower = (
            TagDefinition(
                stable_key=key,
                display_name=name,
                authority=TagAuthority.OFFICIAL,
                semantic_kind=TagSemanticKind.RESTRICTION,
                value_type=TagValueType.NONE,
                restriction_type="wiring-placement",
                moderation_status=TagModerationStatus.APPROVED,
                applicabilities=[TagApplicability(build_kind="Door")],
            )
            for key, name in (("test_broad_tier", "Test broad tier"), ("test_narrow_tier", "Test narrow tier"))
        )
        session.add_all([broader, narrower])
        await session.flush()
        session.add(TagRelation(source_tag_id=narrower.id, target_tag_id=broader.id, relation_kind="is_a"))

    factory = partial(
        SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER, verification_code_pepper="test-pepper"
    )
    app = route_app([router], overrides={})
    app.state.runtime = SimpleNamespace(
        open=lambda context: replace(build_application(), tags=TagService(uow_factory=factory))
    )
    async with httpx.AsyncClient(transport=asgi_transport(app), base_url="http://test") as client:
        response = await client.get(
            "/tags", params={"kind": "restriction", "authority": "official", "sort": "rules", "q": "Test"}
        )

    assert response.status_code == 200
    items = {tag["id"]: tag for tag in response.json()["items"]}
    assert items[broader.id]["applies_to"] == ["Door"]
    assert items[narrower.id]["applies_to"] == ["Door"]
    assert items[narrower.id]["broader"] == [broader.id]
