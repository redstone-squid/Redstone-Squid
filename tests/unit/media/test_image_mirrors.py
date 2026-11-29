import socket
from datetime import datetime, timedelta
from hashlib import sha256
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, Mock, create_autospec
from uuid import uuid4

import pytest
from yarl import URL

from squid.core.actors import ActingContext
from squid.core.artifacts.infrastructure import LocalArtifactStore
from squid.core.media.application.commands import MediaProcessingRequest
from squid.core.media.application.image_mirrors import BuildMediaWorker, MirrorClaim, RetainedPreviewClaim
from squid.core.media.application.services import MediaProcessingService
from squid.core.media.infrastructure.image_mirrors import (
    BuildImageSourceFetcher,
    fetch_image,
    imgur_image,
    public_socket,
)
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
        self.pending_thumbnail = (claim, b"existing mirror") if claim else None
        self.thumbnails: list[tuple[MirrorClaim, bytes, bytes, str]] = []
        self.retained: RetainedPreviewClaim | None = None
        self.retained_previews: list[tuple[RetainedPreviewClaim, bytes, bytes]] = []
        self.stored: list[tuple[MirrorClaim, bytes, str, str]] = []

    async def source_messages(self, build_id: int) -> list[tuple[int, int]]:
        raise AssertionError("Unexpected source message lookup")

    async def claim_retained_preview(self) -> RetainedPreviewClaim | None:
        claim, self.retained = self.retained, None
        return claim

    async def store_retained_previews(self, claim: RetainedPreviewClaim, square: bytes, medium: bytes) -> None:
        self.retained_previews.append((claim, square, medium))

    async def claim(self, *, read_embeds: bool) -> MirrorClaim | None:
        claim, self.pending = self.pending, None
        return claim

    async def back_off(self, claim: MirrorClaim, host: str | None, delay: timedelta) -> None:
        raise AssertionError("Unexpected rate limit")

    async def defer(self, claim: MirrorClaim, until: datetime) -> None:
        raise AssertionError("Unexpected cooldown")

    async def store(self, claim: MirrorClaim, content: bytes, content_type: str, public_url: str) -> None:
        self.stored.append((claim, content, content_type, public_url))

    async def claim_thumbnail(self) -> tuple[MirrorClaim, bytes | None] | None:
        pending, self.pending_thumbnail = self.pending_thumbnail, None
        return pending

    async def store_previews(self, claim: MirrorClaim, square: bytes, medium: bytes, base_url: str) -> None:
        self.thumbnails.append((claim, square, medium, base_url))


class MirrorScope(FakeUnitOfWork[Mirrors]):
    @property
    def image_mirrors(self) -> Mirrors:
        return self.state

    @property
    def media_jobs(self) -> Mirrors:
        return self.state


async def test_build_media_worker_generates_both_preview_sizes_for_links_and_uploads(tmp_path: Path) -> None:
    claim = MirrorClaim(id=uuid4(), build_id=7, url="https://example.org/a.png", attempts=1)
    mirrors = Mirrors(claim)
    state = CommittedState(mirrors, clone=lambda value: value)
    retained_source = b"retained image"
    retained = RetainedPreviewClaim(10, "output", len(retained_source), sha256(retained_source).hexdigest(), 1)
    (tmp_path / retained.object_key).write_bytes(retained_source)
    mirrors.retained = retained

    async def fetch(claim: MirrorClaim, path: Path) -> None:
        path.write_bytes(claim.url.encode())

    async def process(request: MediaProcessingRequest, *, context: ActingContext) -> Mock:
        request.output_path.write_bytes(request.source_path.read_bytes() + b"!")
        return Mock(report=Mock(output=Mock(content_type="image/webp")))

    processing = create_autospec(MediaProcessingService, instance=True)
    processing.process.side_effect = process

    async def previews(source: Path, output: Path, medium: Path) -> None:
        output.write_bytes(source.read_bytes() + b" thumbnail")
        medium.write_bytes(source.read_bytes() + b" medium")

    worker = BuildMediaWorker(
        processing,
        "https://cdn.test/",
        artifacts=LocalArtifactStore(tmp_path),
        fetch=fetch,
        previews=previews,
        uow_factory=lambda: MirrorScope(state),
    )
    context = ActingContext.worker("image-mirrors")

    await worker.process_links(context=context)
    await worker.process_links(context=context)
    await worker.process_retained(context=context)
    await worker.process_retained(context=context)

    assert mirrors.stored == [
        (claim, b"https://example.org/a.png!", "image/webp", f"https://cdn.test/v1/builds/7/images/{claim.id}")
    ]
    assert mirrors.thumbnails == [
        (
            claim,
            b"existing mirror thumbnail",
            b"existing mirror medium",
            f"https://cdn.test/v1/builds/7/images/{claim.id}/thumbnail",
        )
    ]

    assert mirrors.retained_previews == [(retained, b"retained image thumbnail", b"retained image medium")]


def test_imgur_album_uses_the_cover_image_id() -> None:
    page = b'<meta content="https://i.imgur.com/abc123.png" property="og:image">'
    assert str(imgur_image(page)) == "https://i.imgur.com/abc123.png"


@pytest.mark.parametrize("target", ["", "https://example.com/a.png", "https://i.imgur.com/removed.png"])
def test_imgur_requires_an_image_on_its_media_host(target: str) -> None:
    with pytest.raises(ValueError, match="no downloadable image"):
        imgur_image(f'<meta property="og:image" content="{target}">'.encode())


@pytest.mark.parametrize("imgur", [True, False], ids=["imgur-cover", "pasted-attachment"])
async def test_mirror_uses_only_the_matching_image_in_the_source_post(imgur: bool) -> None:
    uow_factory = MagicMock()
    mirrors = uow_factory.return_value.__aenter__.return_value.image_mirrors
    mirrors.source_messages = AsyncMock(return_value=[(9, 10)])
    discord = MagicMock()
    source = URL("https://imgur.com/a/album" if imgur else "https://cdn.discordapp.com/attachments/1/2/picture.png")
    thumbnail = "https://i.imgur.com/cover.jpg" if imgur else str(source)
    proxy = (
        "https://images-ext-1.discordapp.net/external/key/https/i.imgur.com/cover.jpg"
        if imgur
        else "https://media.discordapp.net/attachments/1/2/picture.png?hm=signed"
    )
    discord.http.get_message = AsyncMock(
        return_value={
            "attachments": [],
            "embeds": [
                {
                    "url": "https://imgur.com/a/other",
                    "thumbnail": {
                        "url": "https://i.imgur.com/wrong.jpg",
                        "proxy_url": "https://images-ext-1.discordapp.net/other",
                    },
                },
                {"url": str(source), "thumbnail": {"url": thumbnail, "proxy_url": proxy}},
            ],
        }
    )
    fetcher = BuildImageSourceFetcher(uow_factory, discord)
    result = await fetcher.source_post_image(42, source, None if imgur else "2")
    mirrors.source_messages.assert_awaited_once_with(42)
    assert result == proxy
    discord.http.get_message.assert_awaited_once_with(9, 10)
