import socket
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import Mock, create_autospec

import pytest

from squid.core.actors import ActingContext
from squid.core.media.application.commands import MediaProcessingRequest
from squid.core.media.application.image_mirrors import BuildImageMirrorWorker, MirrorClaim
from squid.core.media.application.services import MediaProcessingService
from squid.core.media.infrastructure.image_mirrors import fetch_image, imgur_image, public_socket
from tests.support.unit_of_work import CommittedState, FakeUnitOfWork


@pytest.mark.parametrize("address", ["127.0.0.1", "192.168.0.1", "169.254.169.254", "100.64.0.1", "224.0.0.1", "::1"])
def test_socket_rejects_nonpublic_destination(address: str) -> None:
    with pytest.raises(ValueError, match="public IPv4"):
        public_socket((socket.AF_INET, socket.SOCK_STREAM, 0, "", (address, 80)))


@pytest.mark.parametrize("url", ["file:///tmp/content", "https://user@example.org/img", "http://example.org:123/img"])
async def test_fetch_rejects_invalid_urls_before_opening_destination(url: str, tmp_path: Path) -> None:
    path = tmp_path / "image"
    with pytest.raises(ValueError, match="Unsupported image URL"):
        await fetch_image(url, path)
    assert not path.exists()


class Mirrors:
    def __init__(self, claim: MirrorClaim | None) -> None:
        self.pending = claim
        self.stored: list[tuple[MirrorClaim, bytes, str, str]] = []

    async def claim(self, *, read_embeds: bool) -> MirrorClaim | None:
        claim, self.pending = self.pending, None
        return claim

    async def back_off(self, claim: MirrorClaim, host: str | None, delay: timedelta) -> None:
        raise AssertionError("Unexpected rate limit")

    async def defer(self, claim: MirrorClaim, until: datetime) -> None:
        raise AssertionError("Unexpected cooldown")

    async def store(self, claim: MirrorClaim, content: bytes, content_type: str, public_url: str) -> None:
        self.stored.append((claim, content, content_type, public_url))


class MirrorScope(FakeUnitOfWork[Mirrors]):
    @property
    def image_mirrors(self) -> Mirrors:
        return self.state


async def test_mirror_worker_copies_a_claimed_image_through_its_unit_of_work() -> None:
    claim = MirrorClaim(id=3, build_id=7, url="https://example.org/a.png", attempts=1)
    mirrors = Mirrors(claim)
    state = CommittedState(mirrors, clone=lambda value: value)

    async def fetch(claim: MirrorClaim, path: Path) -> None:
        path.write_bytes(claim.url.encode())

    async def process(request: MediaProcessingRequest, *, context: ActingContext) -> Mock:
        request.output_path.write_bytes(request.source_path.read_bytes() + b"!")
        return Mock(report=Mock(output=Mock(content_type="image/webp")))

    processing = create_autospec(MediaProcessingService, instance=True)
    processing.process.side_effect = process
    worker = BuildImageMirrorWorker(
        processing, "https://cdn.test/", fetch=fetch, uow_factory=lambda: MirrorScope(state)
    )
    context = ActingContext.worker("image-mirrors")

    await worker.process(context=context)
    await worker.process(context=context)

    assert mirrors.stored == [
        (claim, b"https://example.org/a.png!", "image/webp", "https://cdn.test/v1/builds/7/images/3")
    ]


def test_imgur_album_uses_the_cover_image_id() -> None:
    page = b'<meta content="https://i.imgur.com/abc123.png" property="og:image">'
    assert str(imgur_image(page)) == "https://i.imgur.com/abc123.png"


@pytest.mark.parametrize("target", ["", "https://example.com/a.png", "https://i.imgur.com/removed.png"])
def test_imgur_requires_an_image_on_its_media_host(target: str) -> None:
    with pytest.raises(ValueError, match="no downloadable image"):
        imgur_image(f'<meta property="og:image" content="{target}">'.encode())
