"""Bound request buffering before validation and idempotency fingerprinting."""

from collections.abc import Callable
from http import HTTPStatus

from litestar import Request
from litestar.exceptions import HTTPException
from litestar.types import ASGIApp, Receive, ReceiveMessage, Scope, Send

from squid.api.errors import handle_http_error

DEFAULT_MAX_REQUEST_BODY_BYTES = 256 * 1024
_UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
_STREAMS_OWN_BODY = "__squid_streams_own_body__"


def streams_own_body[EndpointT: Callable[..., object]](endpoint: EndpointT) -> EndpointT:
    """Exempt one endpoint from buffering, because it bounds its own stream.

    Apply this decorator to endpoints that enforce their own upload limits.
    The middleware reads this marker from the matched handler, so moving an
    endpoint does not require a second path list to be updated.
    """
    setattr(endpoint, _STREAMS_OWN_BODY, True)
    return endpoint


class BoundedRequestBodyMiddleware:
    """Buffer mutation request bodies up to a limit, rejecting larger bodies with 413.

    Content-Length can reject a request early, but streamed bytes are counted too.
    Accepted chunks are replayed as one request body. Paths marked by
    `streams_own_body` bypass buffering and must enforce their own limits.
    """

    def __init__(
        self,
        app: ASGIApp,
        *,
        max_bytes: int = DEFAULT_MAX_REQUEST_BODY_BYTES,
    ) -> None:
        if max_bytes < 1:
            msg = "request body limit must be positive"
            raise ValueError(msg)
        self._app = app
        self._max_bytes = max_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if not self._must_bound(scope):
            await self._app(scope, receive, send)
            return
        if self._declared_length_exceeds(scope) or (buffered := await self._read_bounded(receive)) is None:
            await self._reject(scope, receive, send)
            return

        async def replay_receive() -> ReceiveMessage:
            nonlocal buffered
            if buffered is not None:
                message, buffered = buffered, None
                return message
            return await receive()

        await self._app(scope, replay_receive, send)

    def _must_bound(self, scope: Scope) -> bool:
        if scope["type"] != "http" or scope.get("method") not in _UNSAFE_METHODS:
            return False
        # Litestar resolves the native handler before entering route middleware.
        handler = scope.get("route_handler")
        return not getattr(getattr(handler, "fn", None), _STREAMS_OWN_BODY, False)

    def _declared_length_exceeds(self, scope: Scope) -> bool:
        for name, raw_value in scope.get("headers", ()):
            if name.lower() != b"content-length":
                continue
            try:
                if int(raw_value) > self._max_bytes:
                    return True
            except ValueError:
                continue
        return False

    async def _read_bounded(self, receive: Receive) -> ReceiveMessage | None:
        body = bytearray()
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return message
            if message["type"] != "http.request":
                continue
            chunk = message.get("body", b"")
            if len(body) + len(chunk) > self._max_bytes:
                return None
            if message.get("more_body", False):
                body.extend(chunk)
                continue
            if not body:
                return message
            body.extend(chunk)
            return {"type": "http.request", "body": bytes(body), "more_body": False}

    async def _reject(self, scope: Scope, receive: Receive, send: Send) -> None:
        error = HTTPException(
            status_code=HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
            detail=f"Request bodies are limited to {self._max_bytes} bytes.",
        )
        request = Request(scope, receive=receive)
        response = handle_http_error(request, error)
        await response.to_asgi_response(app=None, request=request)(scope, receive, send)
