"""REST API locale negotiation and ambient request binding."""

import re

from litestar import Request
from litestar.datastructures import MutableScopeHeaders
from litestar.types import ASGIApp, Message, Receive, Scope, Send

from squid.core.i18n import localization_for, negotiate_locale
from squid_i18n import localization_scope

_QUALITY = re.compile(r"(?:0(?:\.[0-9]{0,3})?|1(?:\.0{0,3})?)")


def _parse_accept_language(header: str) -> list[str]:
    """Parse an `Accept-Language` header into tags ordered by descending quality."""
    weighted: list[tuple[float, str]] = []
    for part in header.split(","):
        part = part.strip()
        if not part:
            continue
        tag, _sep, params = part.partition(";")
        tag = tag.strip()
        if not tag or tag == "*":
            continue
        quality = 1.0
        for param in params.split(";"):
            param = param.strip()
            if param.lower().startswith("q="):
                weight = param[2:]
                quality = float(weight) if _QUALITY.fullmatch(weight) else 0.0
        if quality > 0:
            weighted.append((quality, tag))
    # Stable sort: equal-quality tags keep the header's original relative order.
    weighted.sort(key=lambda item: item[0], reverse=True)
    return [tag for _quality, tag in weighted]


def locale_for_request(request: Request) -> str:
    """Negotiate once per request, including requests handled outside the middleware."""
    cached = request.state.get("response_locale")
    if isinstance(cached, str):
        return cached
    languages = ",".join(request.headers.getall("accept-language", []))
    locale = negotiate_locale(*_parse_accept_language(languages))
    request.state.response_locale = locale
    return locale


class LocaleContextMiddleware:
    """Bind the negotiated localization for the duration of one HTTP request."""

    def __init__(self, app: ASGIApp) -> None:
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return

        locale = locale_for_request(Request(scope))

        async def localized_response(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableScopeHeaders.from_message(message)
                varies = {key.strip().lower() for value in headers.getall("vary", []) for key in value.split(",")}
                if not varies.intersection({"*", "accept-language"}):
                    headers.add("vary", "Accept-Language")
            await send(message)

        with localization_scope(localization_for(locale)):
            await self._app(scope, receive, localized_response)
