"""Read the ready media outputs attached to approved builds."""

from dataclasses import dataclass
from typing import Literal, Protocol
from uuid import UUID

from squid.core.actors import ActingContext
from squid.core.artifacts import ArtifactStore
from squid.core.media.domain.models import IMAGE_CONTENT_TYPES
from squid.core.media.models import MediaArtifactRecord
from squid.core.unit_of_work import UnitOfWork, UnitOfWorkFactory


class PublishedMediaRepository(Protocol):
    async def mirrored_images(self, build_id: int) -> list[tuple[str, UUID]]: ...
    async def mirror_content(self, build_id: int, mirror_id: UUID) -> tuple[str, bytes] | None: ...
    async def thumbnail_content(self, build_id: int, mirror_id: UUID, *, medium: bool) -> bytes | None: ...
    async def published_outputs(
        self, build_id: int, *, upload_id: UUID | None, approved_only: bool = True
    ) -> list[MediaArtifactRecord]: ...


class PublishedMediaUnitOfWork(UnitOfWork, Protocol):
    @property
    def media_jobs(self) -> PublishedMediaRepository: ...


@dataclass(frozen=True, slots=True)
class PublishedMediaItem:
    kind: Literal["image", "video"]
    url: str
    width: int | None
    height: int | None
    source_url: str | None = None


class PublishedBuildMedia:
    def __init__(
        self,
        uow_factory: UnitOfWorkFactory[PublishedMediaUnitOfWork],
        artifacts: ArtifactStore,
        *,
        public_base_url: str,
    ) -> None:
        self._uow_factory = uow_factory
        self.artifacts = artifacts
        self._public_base_url = public_base_url.rstrip("/")

    async def outputs(
        self, build_id: int, *, context: ActingContext, upload_id: UUID | None = None, unreviewed: bool = False
    ) -> list[MediaArtifactRecord]:
        """Return outputs retained by a receipt for this build's own submission.

        Only approved builds have outputs unless `unreviewed` is set, which the caller may
        pass only after checking that the viewer can see the build.
        """
        with context.scope():
            async with self._uow_factory() as uow:
                return await uow.media_jobs.published_outputs(
                    build_id, upload_id=upload_id, approved_only=not unreviewed
                )

    async def gallery(
        self, build_id: int, *, context: ActingContext, unreviewed: bool = False
    ) -> list[PublishedMediaItem]:
        """Return unique image and video URLs in retained output order; see `outputs` for `unreviewed`."""
        with context.scope():
            items: list[PublishedMediaItem] = []
            seen: set[str] = set()
            for artifact in await self.outputs(build_id, context=context, unreviewed=unreviewed):
                if artifact.sha256 in seen:
                    continue
                seen.add(artifact.sha256)
                url = f"{self._public_base_url}/v1/builds/{build_id}/media/{artifact.upload_id}/content"
                items.append(
                    PublishedMediaItem(
                        "image" if artifact.content_type in IMAGE_CONTENT_TYPES else "video",
                        url,
                        artifact.width,
                        artifact.height,
                    )
                )
            for source, mirror_id in await self.mirrored_images(build_id, context=context):
                url = f"{self._public_base_url}/v1/builds/{build_id}/images/{mirror_id}"
                items.append(PublishedMediaItem("image", url, None, None, source))
            return items

    async def mirrored_images(self, build_id: int, *, context: ActingContext) -> list[tuple[str, UUID]]:
        with context.scope():
            async with self._uow_factory() as uow:
                return await uow.media_jobs.mirrored_images(build_id)

    async def mirror_content(
        self, build_id: int, mirror_id: UUID, *, context: ActingContext
    ) -> tuple[str, bytes] | None:
        with context.scope():
            async with self._uow_factory() as uow:
                return await uow.media_jobs.mirror_content(build_id, mirror_id)

    async def thumbnail_content(
        self, build_id: int, mirror_id: UUID, *, medium: bool, context: ActingContext
    ) -> bytes | None:
        with context.scope():
            async with self._uow_factory() as uow:
                return await uow.media_jobs.thumbnail_content(build_id, mirror_id, medium=medium)
