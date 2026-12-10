"""Mirror linked images and generate previews for published build images."""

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
from squid.core.media.errors import InvalidMediaError, MediaLimitExceededError, MediaProcessingError
from squid.core.unit_of_work import UnitOfWork, UnitOfWorkFactory

PREVIEW_VERSION = 1
"""The preview encoding in use. Raising it regenerates every stored preview, keeping the old ones until then."""

DISCORD_IMAGE_PROXIES = {"images-ext-1.discordapp.net", "images-ext-2.discordapp.net"}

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
                self.delay = max(self.delay, delay)
            except TypeError, ValueError, OverflowError:
                pass


class ImageMirrorDeferred(Exception):
    pass


class ImageMirrorRepository(Protocol):
    async def source_messages(self, build_id: int) -> list[tuple[int, int]]: ...

    async def claim_thumbnail(self) -> tuple[MirrorClaim, bytes | None] | None: ...

    async def store_previews(self, claim: MirrorClaim, square: bytes, medium: bytes, base_url: str) -> None: ...

    async def claim(self, *, read_embeds: bool) -> MirrorClaim | None: ...

    async def defer(self, claim: MirrorClaim, until: datetime) -> None: ...

    async def back_off(self, claim: MirrorClaim, host: str | None, delay: timedelta) -> None: ...

    async def store(self, claim: MirrorClaim, content: bytes, content_type: str, public_url: str) -> None: ...


class RetainedPreviewRepository(Protocol):
    async def claim_retained_preview(self) -> RetainedPreviewClaim | None: ...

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
        previews: Callable[[Path, Path, Path], Awaitable[None]],
        uow_factory: UnitOfWorkFactory[ImageMirrorUnitOfWork],
    ) -> None:
        self.artifacts = artifacts
        self.read_embeds = read_embeds
        self.fetch = fetch
        self.previews = previews
        self.public_base_url = public_base_url.rstrip("/")
        self.processing = processing
        self._uow_factory = uow_factory

    async def process_links(self) -> None:
        await self._mirror_image()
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
                await uow.image_mirrors.back_off(
                    claim, exc.host if exc.host in DISCORD_IMAGE_PROXIES else URL(claim.url).host, exc.delay
                )
                await uow.commit()
            return
        except (
            ValueError,
            aiohttp.ClientError,
            TimeoutError,
            InvalidMediaError,
            MediaLimitExceededError,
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
        except (
            ValueError,
            aiohttp.ClientError,
            TimeoutError,
            ImageHostRateLimited,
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
        """Preview every retained upload that needs it.

        Finding the next one costs a scan of all retained media, so one run drains the backlog
        and the worker polls rarely. A failed claim waits before it can be claimed again, so
        the loop ends.
        """
        while True:
            async with self._uow_factory() as uow:
                claim = await uow.media_jobs.claim_retained_preview()
                await uow.commit()
            if claim is None:
                return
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
