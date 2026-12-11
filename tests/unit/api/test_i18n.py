"""REST API locale negotiation tests."""

from typing import cast

import httpx
import pytest
from litestar import Request
from litestar.types import Message, Receive, ReceiveMessage, Scope, Send

from squid.api.i18n import LocaleContextMiddleware, _parse_accept_language, locale_for_request
from squid_ui.content.text import current_localization


def _request_with_header(header: str | None) -> Request:
    headers = [(b"accept-language", header.encode())] if header is not None else []
    scope = {"type": "http", "headers": headers}
    return Request(cast(Scope, scope))


def test_parse_accept_language_orders_by_quality() -> None:
    assert _parse_accept_language("fr;q=0.5, en;q=0.9, de") == ["de", "en", "fr"]


def test_declined_exact_locale_does_not_override_an_accepted_language() -> None:
    assert locale_for_request(_request_with_header("zh-CN;Q=0, en-US;q=0.8")) == "en"


def test_parse_accept_language_ignores_wildcard() -> None:
    assert _parse_accept_language("*, en") == ["en"]


@pytest.mark.parametrize("weight", ["not-a-number", "NaN", "inf", "1.1", "1e-1"])
def test_parse_accept_language_handles_malformed_quality(weight: str) -> None:
    assert _parse_accept_language(f"en;q={weight}, zh-CN;q=0.5") == ["zh-CN"]


def test_locale_for_request_defaults_without_header() -> None:
    assert locale_for_request(_request_with_header(None)) == "en"


def test_locale_for_request_matches_supported_locale() -> None:
    assert locale_for_request(_request_with_header("zh-CN")) == "zh-CN"


def test_locale_for_request_negotiates_language_only_match() -> None:
    assert locale_for_request(_request_with_header("zh-TW,zh;q=0.9")) == "zh-CN"


def test_locale_for_request_falls_back_for_unsupported_locale() -> None:
    assert locale_for_request(_request_with_header("fr-FR")) == "en"


@pytest.mark.asyncio
async def test_locale_middleware_binds_and_restores_the_request_localization() -> None:
    seen: list[str | None] = []
    original = current_localization()

    async def app(scope: Scope, receive: Receive, send: Send) -> None:
        del scope, receive
        seen.append(current_localization().locale)
        await send({"type": "http.response.start", "status": 200, "headers": [(b"vary", b"Origin")]})

    middleware = LocaleContextMiddleware(app)
    scope = {"type": "http", "headers": [(b"accept-language", b"zh-CN")]}

    async def receive() -> ReceiveMessage:
        return {"type": "http.disconnect"}

    async def send(message: Message) -> None:
        assert message["type"] == "http.response.start"
        assert (b"vary", b"Origin") in message["headers"]
        assert (b"vary", b"Accept-Language") in message["headers"]

    await middleware(scope, receive, send)  # type: ignore[arg-type]

    assert seen == ["zh-CN"]
    assert current_localization() is original


def test_verify_endpoint_reflects_negotiated_content_language(client: httpx.Client) -> None:
    resp = client.post(
        "/verify",
        json={"uuid": "11111111-1111-1111-1111-111111111111"},
        headers={"Authorization": "wrong-secret", "Accept-Language": "zh-CN"},
    )
    assert resp.status_code == 401
    assert resp.headers["content-language"] == "zh-CN"


def test_verify_endpoint_defaults_content_language(client: httpx.Client) -> None:
    resp = client.post(
        "/verify",
        json={"uuid": "11111111-1111-1111-1111-111111111111"},
        headers={"Authorization": "wrong-secret"},
    )
    assert resp.status_code == 401
    assert resp.headers["content-language"] == "en"
