"""Copy linked build images before their source URLs expire."""

import logging
import tempfile
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import aiohttp
import anyio
import discord

from squid.core.actors import ActingContext
from squid.core.media.application.commands import MediaProcessingRequest
from squid.core.media.application.services import MediaProcessingService
from squid.core.media.domain import MediaKind
from squid.core.media.errors import InvalidMediaError, MediaLimitExceededError, MediaProcessingError
from squid.core.unit_of_work import UnitOfWork, UnitOfWorkFactory


logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class MirrorClaim:
    """One image link claimed for copying. `attempts` fences out workers holding an older claim."""

    id: int
    build_id: int
    url: str
    attempts: int


class ImageMirrorRepository(Protocol):
    async def claim(self) -> MirrorClaim | None: ...

    async def store(self, claim: MirrorClaim, content: bytes, content_type: str, public_url: str) -> None: ...


class ImageMirrorUnitOfWork(UnitOfWork, Protocol):
    @property
    def image_mirrors(self) -> ImageMirrorRepository: ...


class BuildImageMirrorWorker:
    def __init__(
        self,
        processing: MediaProcessingService,
        public_base_url: str,
        *,
        fetch: Callable[[MirrorClaim, Path], Awaitable[None]],
        uow_factory: UnitOfWorkFactory[ImageMirrorUnitOfWork],
    ) -> None:
        self.fetch = fetch
        self.public_base_url = public_base_url.rstrip("/")
        self.processing = processing
        self._uow_factory = uow_factory

    async def process(self, *, context: ActingContext) -> None:
        async with self._uow_factory() as uow:
            claim = await uow.image_mirrors.claim()
            await uow.commit()
        if claim is None:
            return
        try:
            with tempfile.TemporaryDirectory() as directory:
                source = Path(directory) / "source"
                output = Path(directory) / "output"
                await self.fetch(claim, source)
                result = await self.processing.process(
                    MediaProcessingRequest(MediaKind.IMAGE, source, output), context=context
                )
                content = await anyio.Path(output).read_bytes()
        except (
            ValueError,
            aiohttp.ClientError,
            discord.HTTPException,
            discord.RateLimited,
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
