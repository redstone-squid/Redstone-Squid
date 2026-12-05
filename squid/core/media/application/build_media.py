"""Read the ready media outputs attached to approved builds."""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal, Protocol
from urllib.parse import urlsplit
from uuid import UUID

from squid.core.actors import ActingContext
from squid.core.artifacts import ArtifactStore
from squid.core.builds.domain import BuildStatus
from squid.core.builds.domain.models import PublicBuildPreview
from squid.core.builds.models import BuildLink
from squid.core.media.domain import VideoEmbed
from squid.core.media.domain.models import IMAGE_CONTENT_TYPES
from squid.core.media.models import MediaArtifactRecord
from squid.core.unit_of_work import UnitOfWork, UnitOfWorkFactory


class PublishedMediaRepository(Protocol):
    async def mirror_content(self, build_id: int, mirror_id: UUID) -> tuple[str, bytes] | None: ...
    async def thumbnail_content(self, build_id: int, mirror_id: UUID, *, medium: bool) -> bytes | None: ...
    async def retained_preview_content(self, build_id: int, upload_id: UUID, *, medium: bool) -> bytes | None: ...
    async def published_outputs(
        self, build_id: int, *, upload_id: UUID | None, approved_only: bool = True
    ) -> list[MediaArtifactRecord]: ...


class GalleryBuild(Protocol):
    """The parts of a build its gallery reads; a loaded `Build` is one."""

    @property
    def id(self) -> int: ...
    @property
    def submission_status(self) -> BuildStatus | None: ...
    @property
    def links(self) -> Sequence[BuildLink]: ...


class PublishedMediaUnitOfWork(UnitOfWork, Protocol):
    @property
    def media_jobs(self) -> PublishedMediaRepository: ...


@dataclass(frozen=True, slots=True)
class PublishedMediaItem:
    kind: Literal["image", "video", "render"]
    url: str
    width: int | None = None
    height: int | None = None
    source_url: str | None = None
    thumbnail_url: str | None = None
    medium_url: str | None = None
    content_type: str | None = None
    """The file's media type, known only for retained uploads."""
    embed_url: str | None = None
    """A player for a linked video from a host the site can embed."""

    @classmethod
    def retained(
        cls,
        base_url: str,
        build_id: int,
        upload_id: UUID,
        *,
        kind: Literal["image", "video"],
        width: int | None,
        height: int | None,
        preview_ready: bool,
        content_type: str | None = None,
    ) -> PublishedMediaItem:
        url = f"{base_url}/v1/builds/{build_id}/media/{upload_id}"
        return cls(
            kind,
            f"{url}/content",
            width,
            height,
            thumbnail_url=f"{url}/thumbnail" if preview_ready else None,
            medium_url=f"{url}/thumbnail?size=medium" if preview_ready else None,
            content_type=content_type,
        )

    @classmethod
    def linked(cls, build: GalleryBuild) -> list[PublishedMediaItem]:
        approved = build.submission_status is BuildStatus.APPROVED
        items: list[PublishedMediaItem] = [
            cls(
                kind,
                (link.mirrored_url if approved and kind == "image" else None) or link.url,
                source_url=link.url,
                thumbnail_url=link.thumbnail_url if approved else None,
                medium_url=link.medium_url if approved else None,
            )
            for kind in ("render", "image")
            for link in build.links
            if link.media_type == kind
        ]
        for link in build.links:
            if link.media_type == "video":
                embed = VideoEmbed.from_url(link.url)
                items.append(
                    cls(
                        "video",
                        link.url,
                        source_url=link.url,
                        thumbnail_url=embed.thumbnail_url if embed else None,
                        embed_url=embed.player_url if embed else None,
                    )
                )
        return items

    def as_preview(self) -> PublicBuildPreview | None:
        # A video is previewed by a still from it, which is only known once generated.
        url = (self.medium_url or self.thumbnail_url) if self.kind == "video" else self.url
        if url is None:
            return None
        if self.source_url is not None:
            parsed = urlsplit(url)
            if parsed.scheme != "https" or not parsed.netloc:
                return None
        return PublicBuildPreview(self.kind, url, self.width, self.height, self.thumbnail_url, self.medium_url)

    @staticmethod
    def select_preview(
        items: list[PublishedMediaItem], *, retained: PublicBuildPreview | None = None
    ) -> PublicBuildPreview | None:
        """Prefer renders, then images, then video stills; a retained upload leads its kind."""
        for kind in ("render", "image", "video"):
            if retained is not None and retained.kind == kind:
                return retained
            for item in items:
                if item.kind == kind and (preview := item.as_preview()) is not None:
                    return preview
        return None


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

    async def gallery(self, build: GalleryBuild, *, context: ActingContext) -> list[PublishedMediaItem]:
        """Return retained uploads and linked media for a build the viewer can see."""
        approved = build.submission_status is BuildStatus.APPROVED
        items: list[PublishedMediaItem] = []
        seen: set[str] = set()
        for artifact in await self.outputs(build.id, context=context, unreviewed=not approved):
            if artifact.sha256 in seen:
                continue
            seen.add(artifact.sha256)
            items.append(
                PublishedMediaItem.retained(
                    self._public_base_url,
                    build.id,
                    artifact.upload_id,
                    kind="image" if artifact.content_type in IMAGE_CONTENT_TYPES else "video",
                    width=artifact.width,
                    height=artifact.height,
                    preview_ready=approved and bool(artifact.preview_ready),
                    content_type=artifact.content_type,
                )
            )
        return [*items, *PublishedMediaItem.linked(build)]

    async def retained_preview_content(
        self, build_id: int, upload_id: UUID, *, medium: bool, context: ActingContext
    ) -> bytes | None:
        with context.scope():
            async with self._uow_factory() as uow:
                return await uow.media_jobs.retained_preview_content(build_id, upload_id, medium=medium)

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
