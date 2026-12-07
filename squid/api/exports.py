"""HTTP delivery for completed data exports."""

from collections.abc import AsyncIterator
from typing import Annotated, Any

import anyio
from litestar import Request
from litestar.params import QueryParameter
from litestar.response import Stream
from litestar.types import ASGIApp, Receive, Scope, Send

from squid.core.exports import Download, ExportFormat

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
    """Keep the temporary file open through delivery and close it on every exit."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        request = Request(scope)
        try:
            await self.app(scope, receive, send)
        finally:
            if download := request.state.get("export_download"):
                download.file.close()


def export_response(request: Request, name: str, download: Download) -> Stream:
    request.state.export_download = download

    async def chunks() -> AsyncIterator[bytes]:
        while chunk := await anyio.to_thread.run_sync(download.file.read, 64 * 1024):
            yield chunk

    return Stream(
        chunks(),
        media_type=download.media_type,
        headers={
            "Content-Length": str(download.size),
            "Content-Disposition": f'attachment; filename="squid-{name}.{download.extension}"',
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )
