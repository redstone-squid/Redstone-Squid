"""The notice has to be readable before anyone has an account to read it with."""

from litestar import Request

from squid.api.v1.privacy import get_notice
from squid.core.accounts.domain import PRIVACY_NOTICE_VERSION
from tests.support.litestar import make_request


def request_with_locale(header: str | None) -> Request:
    headers = [(b"accept-language", header.encode())] if header is not None else []
    return make_request({"type": "http", "headers": headers})


async def test_the_notice_is_served_with_the_version_it_names() -> None:
    notice = (await get_notice.fn(request_with_locale(None))).content
    assert notice.version == PRIVACY_NOTICE_VERSION
    assert notice.body
