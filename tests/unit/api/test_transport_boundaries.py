"""Transport-level request and private-response boundaries."""

from uuid import UUID

from httpx import ASGITransport, AsyncClient
from litestar import Controller, Litestar, Request, get, post
from litestar.exceptions import HTTPException
from litestar.middleware import DefineMiddleware
from litestar.params import FromPath

from squid.api.private_responses import PrivateResponseHeadersMiddleware
from squid.api.request_body import BoundedRequestBodyMiddleware

_DRAFT_ID = UUID("64760b2f-b352-45e0-9ed1-67b9da901992")


async def test_oversized_body_is_rejected_before_a_handler_without_an_idempotency_key() -> None:
    calls = 0

    @post(status_code=200, path="/mutation")
    async def mutation(request: Request) -> dict[str, int]:
        nonlocal calls
        calls += 1
        return {"size": len(await request.body())}

    app = Litestar(route_handlers=[mutation], middleware=[DefineMiddleware(BoundedRequestBodyMiddleware, max_bytes=32)])
    # Litestar and httpx describe the same ASGI callable with different scope types.
    async with AsyncClient(transport=ASGITransport(app=app), base_url="https://api.test") as client:  # type: ignore[bad-argument-type]
        response = await client.post("/mutation", content=b"x" * 33, headers={"Content-Type": "application/json"})

    assert response.status_code == 413
    assert response.headers["content-type"].startswith("application/problem+json")
    assert response.json()["status"] == 413
    assert calls == 0


async def test_chunked_body_is_bounded_without_a_content_length() -> None:
    calls = 0

    @post(status_code=200, path="/mutation")
    async def mutation(request: Request) -> dict[str, int]:
        nonlocal calls
        calls += 1
        return {"size": len(await request.body())}

    async def content():
        yield b"x" * 20
        yield b"y" * 20

    app = Litestar(route_handlers=[mutation], middleware=[DefineMiddleware(BoundedRequestBodyMiddleware, max_bytes=32)])
    # Litestar and httpx describe the same ASGI callable with different scope types.
    async with AsyncClient(transport=ASGITransport(app=app), base_url="https://api.test") as client:  # type: ignore[bad-argument-type]
        response = await client.post("/mutation", content=content())

    assert response.status_code == 413
    assert calls == 0


async def test_private_paths_are_no_store_on_success_and_errors() -> None:

    @get("/v1/submissions/drafts/{draft_id:uuid}", opt={"x-squid-private-response": True})
    async def private_draft(draft_id: FromPath[UUID]) -> dict[str, str]:
        return {"id": str(draft_id)}

    @get("/v1/accounts/me/failure", opt={"x-squid-private-response": True})
    async def private_failure() -> None:
        raise HTTPException(status_code=404)

    class PublicBuilds(Controller):
        path = "/v1/builds"

        @get("/1")
        async def detail(self) -> dict[str, int]:
            return {"id": 1}

    app = Litestar(
        route_handlers=[private_draft, private_failure, PublicBuilds],
        middleware=[DefineMiddleware(PrivateResponseHeadersMiddleware)],
    )
    # Litestar and httpx describe the same ASGI callable with different scope types.
    async with AsyncClient(transport=ASGITransport(app=app), base_url="https://api.test") as client:  # type: ignore[bad-argument-type]
        private_response = await client.get(f"/v1/submissions/drafts/{_DRAFT_ID}")
        error_response = await client.get("/v1/accounts/me/failure")
        public_response = await client.get("/v1/builds/1")

    for response in (private_response, error_response):
        assert response.headers["Cache-Control"] == "no-store"
        assert response.headers["Pragma"] == "no-cache"
    assert public_response.status_code == 200
    assert "Cache-Control" not in public_response.headers
    assert "Pragma" not in public_response.headers
