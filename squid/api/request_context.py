"""Request-scoped correlation: resolve, propagate, and echo a Request-Id header."""

import re
from uuid import uuid4

from litestar.datastructures import Headers, MutableScopeHeaders
from litestar.types import ASGIApp, Message, Receive, Scope, Send

from squid.core.observability import active_telemetry, active_trace_id, bind_correlation_id, unbind_correlation_id

REQUEST_ID_HEADER = "Request-Id"

# Accept UUIDs (with dashes), 32-hex trace ids, and ULIDs, while rejecting whitespace, control
# characters, and absurd lengths so an untrusted inbound value cannot inject into logs or headers.
_VALID_REQUEST_ID = re.compile(r"[A-Za-z0-9._-]{8,128}")

# Minimal W3C traceparent: version 00, 32-hex trace id, 16-hex span id, 2-hex flags.
_TRACEPARENT = re.compile(r"00-([0-9a-f]{32})-([0-9a-f]{16})-[0-9a-f]{2}")


def _traceparent_trace_id(value: str | None) -> str | None:
    """Read a nonzero trace ID from the supported version-00 traceparent format."""
    if value is None:
        return None
    match = _TRACEPARENT.fullmatch(value.strip())
    if match is None or match.group(1) == "0" * 32 or match.group(2) == "0" * 16:
        return None
    return match.group(1)


def resolve_request_id(headers: Headers) -> str:
    """Resolve one correlation id for a request from untrusted inbound headers.

    Prefer a valid Request-Id, then the active trace ID, then a trace ID parsed
    from traceparent. Generate a UUID if none is available. Accepted Request-Id
    values are returned unchanged; invalid values are ignored rather than truncated.
    """
    inbound = headers.get(REQUEST_ID_HEADER)
    if inbound is not None and _VALID_REQUEST_ID.fullmatch(inbound):
        return inbound
    trace_id = active_trace_id()
    if trace_id is not None:
        return trace_id
    parsed = _traceparent_trace_id(headers.get("traceparent"))
    if parsed is not None:
        return parsed
    return uuid4().hex


class RequestContextMiddleware:
    """Bind one correlation id per request and echo it as the Request-Id response header."""

    def __init__(self, app: ASGIApp) -> None:
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return

        request_id = resolve_request_id(Headers.from_scope(scope))
        if telemetry := active_telemetry():
            telemetry.current_span().set_attribute("squid.request_id", request_id)
        token = bind_correlation_id(request_id)

        async def send_with_request_id(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableScopeHeaders.from_message(message)
                del headers[REQUEST_ID_HEADER]
                headers.add(REQUEST_ID_HEADER, request_id)
            await send(message)

        try:
            await self._app(scope, receive, send_with_request_id)
        finally:
            unbind_correlation_id(token)
