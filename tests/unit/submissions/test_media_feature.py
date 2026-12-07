"""Feature-state acceptance tests for submission media routes."""

import pytest
from httpx import AsyncClient

from squid.api.v1.submission_media import router
from squid.api.v1.submissions import authenticated_submission_context
from squid.core.actors import ActingContext, UserActor
from tests.support.litestar import DependencyOverrides, asgi_transport, route_app
from tests.support.runtime import ServingRuntime
from tests.unit.submissions.media_api_fakes import (
    ACCOUNT_ID,
    DRAFT_ID,
    DisabledMediaApplication,
    FakeDrafts,
)

pytestmark = pytest.mark.asyncio


async def test_disabled_media_service_fails_closed_with_service_unavailable() -> None:
    events: list[str] = []
    drafts = FakeDrafts(events)
    overrides: DependencyOverrides = {}

    async def account_dependency() -> ActingContext:
        return ActingContext.direct(UserActor(account_id=ACCOUNT_ID))

    overrides[authenticated_submission_context] = account_dependency
    app = route_app([router], overrides=overrides, handle_errors=True)
    app.state.runtime = ServingRuntime(DisabledMediaApplication(media_jobs=None, submission_drafts=drafts))
    async with AsyncClient(transport=asgi_transport(app), base_url="http://test") as client:
        response = await client.get(f"/submissions/drafts/{DRAFT_ID}/media")
    assert response.status_code == 503
    assert response.json()["resource"] == "submission_media"
    assert events == []
