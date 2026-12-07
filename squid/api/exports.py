"""HTTP delivery for completed data exports."""

from collections.abc import AsyncIterator
from typing import Annotated, Any

import anyio
from litestar import Request
from litestar.params import QueryParameter
from litestar.response import Stream
from litestar.types import ASGIApp, Receive, Scope, Send

from squid.api.security import current_caller
from squid.core.errors import RateLimitedError
from squid.core.exports import Download, ExportFormat

EXPORT_PATHS = frozenset({"/v1/accounts/me/export", "/v1/builds/export", "/v1/records/export", "/v1/search/export"})
MAX_CONCURRENT_EXPORTS = 4

FormatParam = Annotated[ExportFormat, QueryParameter(name="format")]


def export_contract(*, archive: bool = False) -> dict[str, Any]:
    """Describe the two representations of a successful download."""
    tabular = "application/zip" if archive else "text/csv"
    return {
        "200": {
            "description": "Request fulfilled, document follows",
            "content": {
                "application/json": {
                    "schema": {
                        "type": "object",
                        "required": ["manifest", "data"],
                        "properties": {
                            "manifest": {"type": "object"},
                            "data": {
                                "type": "object",
                                "additionalProperties": {"type": "array", "items": {"type": "object"}},
                            },
                        },
                    }
                },
                tabular: {"schema": {"type": "string", **({"format": "binary"} if archive else {})}},
            },
        }
    }


class ExportMiddleware:
    """Bound in-flight exports per worker and own their temporary files through delivery."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        request = Request(scope)
        if request.method != "GET" or request.scope.get("path_template") not in EXPORT_PATHS:
            await self.app(scope, receive, send)
            return
        caller = await current_caller(request)
        if caller.account_id is not None:
            slot = caller.account_id
        else:
            slot = object() if caller.kind == "anonymous" else caller.subject
        active: set[object] = request.app.state.active_exports
        # Both checks and the reservation run without yielding to another request.
        if len(active) >= MAX_CONCURRENT_EXPORTS or slot in active:
            raise RateLimitedError(retry_after=5)
        active.add(slot)
        try:
            await self.app(scope, receive, send)
        finally:
            active.remove(slot)
            if download := request.state.get("export_download"):
                download.file.close()


def export_response(request: Request, name: str, download: Download) -> Stream:
    request.state.export_download = download

    async def chunks() -> AsyncIterator[bytes]:
        while chunk := await anyio.to_thread.run_sync(download.file.read, 64 * 1024):
            yield chunk

    content_type = download.media_type
    if content_type.startswith("text/"):
        content_type += "; charset=utf-8"
    return Stream(
        chunks(),
        headers={
            "Content-Type": content_type,
            "Content-Length": str(download.size),
            "Content-Disposition": f'attachment; filename="squid-{name}.{download.extension}"',
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )
