"""Trusted media preview policy tests."""

from collections.abc import AsyncIterator
from typing import cast
from unittest.mock import Mock

import aiohttp
import pytest

from squid.bot.utils.web import MAX_PREVIEW_PAGE_BYTES, _preview_response, is_trusted_preview_url


@pytest.mark.parametrize(
    "url",
    [
        "http://cdn.discordapp.com/file.png",
        "https://example.com/file.png",
        "https://cdn.discordapp.com@127.0.0.1/file.png",
        "https://cdn.discordapp.com:8443/file.png",
        "https://127.0.0.1/file.png",
        "not a url",
    ],
)
def test_preview_policy_rejects_untrusted_and_ambiguous_urls(url: str) -> None:
    assert is_trusted_preview_url(url) is False


def test_preview_policy_accepts_discord_https_origins() -> None:
    assert is_trusted_preview_url("https://cdn.discordapp.com/attachments/1/2/image.png") is True
    assert is_trusted_preview_url("https://media.discordapp.net/attachments/1/2/image.png") is True


class ChunkedContent:
    def __init__(self, chunks: tuple[bytes, ...]) -> None:
        self.chunks = chunks

    async def iter_chunked(self, size: int) -> AsyncIterator[bytes]:
        for chunk in self.chunks:
            for start in range(0, len(chunk), size):
                yield chunk[start : start + size]


async def test_chunked_preview_stops_at_the_page_size_limit() -> None:
    response = Mock(
        status=200,
        headers={"Content-Type": "text/html"},
        content_length=None,
        charset="utf-8",
        content=ChunkedContent((b"x" * MAX_PREVIEW_PAGE_BYTES, b"x")),
    )

    preview = await _preview_response("https://imgur.com/a/example", cast(aiohttp.ClientResponse, response))

    assert preview["image"] is None
    assert preview["video"] is None
