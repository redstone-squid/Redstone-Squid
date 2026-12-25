"""Mirror linked images, look up linked videos, and generate previews for published build media."""

import logging
import tempfile
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Protocol
from uuid import UUID

import aiohttp
import anyio
from yarl import URL

from squid.core.artifacts import ArtifactStore
from squid.core.media.application.commands import MediaProcessingRequest
from squid.core.media.application.services import MediaProcessingService
from squid.core.media.domain import MediaKind
from squid.core.media.errors import MediaProcessingError
from squid.core.unit_of_work import UnitOfWork, UnitOfWorkFactory

PREVIEW_VERSION = 1
"""The preview encoding in use. Raising it regenerates every stored preview, keeping the old ones until then."""

DISCORD_IMAGE_PROXIES = {"images-ext-1.discordapp.net", "images-ext-2.discordapp.net"}

BILIBILI_API_HOST = "api.bilibili.com"

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class MirrorClaim:
    """One image link claimed for copying. `attempts` fences out workers holding an older claim."""

    id: UUID
    build_id: int
    url: str
    attempts: int
    can_read_embeds: bool = False
    retry_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class LinkedVideo:
    """What a video's host says about it. `url` is the video's own page."""

    url: str
    title: str
    cover_url: str


@dataclass(frozen=True, slots=True)
class RetainedPreviewClaim:
    artifact_id: int
    object_key: str
    byte_size: int
    sha256: str
    attempts: int


class ImageHostRateLimited(Exception):
    def __init__(self, host: str | None, retry_after: str | None) -> None:
        self.host = host
        self.delay = timedelta(hours=1)
        if retry_after:
            try:
                if retry_after.isascii() and retry_after.isdecimal():
                    delay = timedelta(seconds=int(retry_after))
                else:
                    delay = parsedate_to_datetime(retry_after) - datetime.now(UTC)
                # The host picks this value. Postgres can store a date too far ahead for Python to read back.
                self.delay = max(self.delay, min(delay, timedelta(days=7)))
            except TypeError, ValueError, OverflowError:
                pass

    def host_to_pause(self, claim: MirrorClaim) -> str | None:
        """The linked host, whose redirects may lead to the one that refused, or Discord's proxy."""
        return self.host if self.host in DISCORD_IMAGE_PROXIES else URL(claim.url).host


class ImageMirrorDeferred(Exception):
    pass


class ImageMirrorRepository(Protocol):
    async def source_messages(self, build_id: int) -> list[tuple[int, int]]: ...

    async def claim_thumbnail(self) -> tuple[MirrorClaim, bytes | None] | None: ...

    async def store_previews(self, claim: MirrorClaim, square: bytes, medium: bytes, base_url: str) -> None: ...

    async def claim(self, *, read_embeds: bool) -> MirrorClaim | None: ...

    async def defer(self, claim: MirrorClaim, until: datetime) -> None: ...

    async def back_off(self, claim: MirrorClaim, host: str | None, delay: timedelta) -> None: ...

    async def back_off_preview(self, claim: MirrorClaim, host: str | None, delay: timedelta) -> None: ...

    async def store(self, claim: MirrorClaim, content: bytes, content_type: str, public_url: str) -> None: ...

    async def claim_video(self) -> MirrorClaim | None: ...

    async def store_video(self, claim: MirrorClaim, video: LinkedVideo) -> None: ...


class RetainedPreviewRepository(Protocol):
    async def claim_retained_previews(self) -> list[RetainedPreviewClaim]: ...

    async def store_retained_previews(self, claim: RetainedPreviewClaim, square: bytes, medium: bytes) -> None: ...


class ImageMirrorUnitOfWork(UnitOfWork, Protocol):
    @property
    def image_mirrors(self) -> ImageMirrorRepository: ...

    @property
    def media_jobs(self) -> RetainedPreviewRepository: ...


class BuildMediaWorker:
    def __init__(
        self,
        processing: MediaProcessingService,
        public_base_url: str,
        *,
        artifacts: ArtifactStore,
        read_embeds: bool = False,
        fetch: Callable[[MirrorClaim, Path], Awaitable[None]],
        look_up_video: Callable[[str], Awaitable[LinkedVideo]],
        previews: Callable[[Path, Path, Path], Awaitable[None]],
        uow_factory: UnitOfWorkFactory[ImageMirrorUnitOfWork],
    ) -> None:
        self.artifacts = artifacts
        self.read_embeds = read_embeds
        self.fetch = fetch
        self.look_up_video = look_up_video
        self.previews = previews
        self.public_base_url = public_base_url.rstrip("/")
        self.processing = processing
        self._uow_factory = uow_factory

    async def process_links(self) -> None:
        await self._mirror_image()
        await self._look_up_video()
        await self._generate_link_previews()

    async def _mirror_image(self) -> None:
        async with self._uow_factory() as uow:
            claim = await uow.image_mirrors.claim(read_embeds=self.read_embeds)
            await uow.commit()
        if claim is None:
            return
        try:
            with tempfile.TemporaryDirectory() as directory:
                source = Path(directory) / "source"
                output = Path(directory) / "output"
                await self.fetch(claim, source)
                result = await self.processing.process(MediaProcessingRequest(MediaKind.IMAGE, source, output))
                content = await anyio.Path(output).read_bytes()
        except ImageMirrorDeferred:
            assert claim.retry_at is not None
            async with self._uow_factory() as uow:
                await uow.image_mirrors.defer(claim, claim.retry_at)
                await uow.commit()
            return
        except ImageHostRateLimited as exc:
            async with self._uow_factory() as uow:
                await uow.image_mirrors.back_off(claim, exc.host_to_pause(claim), exc.delay)
                await uow.commit()
            return
        except (
            ValueError,
            aiohttp.ClientError,
            TimeoutError,
            MediaProcessingError,
        ) as exc:
            logger.info("Image mirror %s attempt %s failed (%s)", claim.id, claim.attempts, type(exc).__name__)
            return
        async with self._uow_factory() as uow:
            await uow.image_mirrors.store(
                claim,
                content,
                result.report.output.content_type,
                f"{self.public_base_url}/v1/builds/{claim.build_id}/images/{claim.id}",
            )
            await uow.commit()

    async def _look_up_video(self) -> None:
        async with self._uow_factory() as uow:
            claim = await uow.image_mirrors.claim_video()
            await uow.commit()
        if claim is None:
            return
        try:
            video = await self.look_up_video(claim.url)
        except ImageHostRateLimited as exc:
            async with self._uow_factory() as uow:
                await uow.image_mirrors.back_off(claim, exc.host, exc.delay)
                await uow.commit()
            return
        except (ValueError, aiohttp.ClientError, TimeoutError) as exc:
            logger.info("Video lookup %s attempt %s failed (%s)", claim.id, claim.attempts, type(exc).__name__)
            return
        async with self._uow_factory() as uow:
            await uow.image_mirrors.store_video(claim, video)
            await uow.commit()

    async def _generate_link_previews(self) -> None:
        async with self._uow_factory() as uow:
            pending = await uow.image_mirrors.claim_thumbnail()
            await uow.commit()
        if pending is None:
            return
        claim, mirrored = pending
        try:
            with tempfile.TemporaryDirectory() as directory:
                source = Path(directory) / "source"
                if mirrored is None:
                    await self.fetch(claim, source)
                else:
                    await anyio.Path(source).write_bytes(mirrored)
                square_content, medium_content = await self._encode_previews(source)
        except ImageHostRateLimited as exc:
            async with self._uow_factory() as uow:
                await uow.image_mirrors.back_off_preview(claim, exc.host_to_pause(claim), exc.delay)
                await uow.commit()
            return
        except (
            ValueError,
            aiohttp.ClientError,
            TimeoutError,
            MediaProcessingError,
        ) as exc:
            logger.info("Linked image preview %s attempt %s failed (%s)", claim.id, claim.attempts, type(exc).__name__)
            return
        async with self._uow_factory() as uow:
            await uow.image_mirrors.store_previews(
                claim,
                square_content,
                medium_content,
                f"{self.public_base_url}/v1/builds/{claim.build_id}/images/{claim.id}/thumbnail",
            )
            await uow.commit()

    async def process_retained(self) -> None:
        """Drain small batches sequentially so encoding stays within the worker's resource budget."""
        while True:
            async with self._uow_factory() as uow:
                claims = await uow.media_jobs.claim_retained_previews()
                await uow.commit()
            if not claims:
                return
            for claim in claims:
                try:
                    with tempfile.TemporaryDirectory() as directory:
                        source = Path(directory) / "source"
                        downloaded = await self.artifacts.get_path(claim.object_key, source, max_bytes=claim.byte_size)
                        if (
                            downloaded is None
                            or downloaded.byte_size != claim.byte_size
                            or downloaded.sha256 != claim.sha256
                        ):
                            logger.warning("Retained preview source %s is missing or has changed", claim.artifact_id)
                            continue
                        square, medium = await self._encode_previews(source)
                except ValueError, MediaProcessingError, TimeoutError:
                    logger.warning(
                        "Retained preview %s attempt %s failed", claim.artifact_id, claim.attempts, exc_info=True
                    )
                    continue
                async with self._uow_factory() as uow:
                    await uow.media_jobs.store_retained_previews(claim, square, medium)
                    await uow.commit()

    async def _encode_previews(self, source: Path) -> tuple[bytes, bytes]:
        square = source.with_name("square.webp")
        medium = source.with_name("medium.webp")
        await self.previews(source, square, medium)
        return await anyio.Path(square).read_bytes(), await anyio.Path(medium).read_bytes()
