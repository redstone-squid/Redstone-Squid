"""Store and verify private originals. Callers authorize access through the owning build or draft."""

import asyncio
import hashlib
import mimetypes
from dataclasses import asdict, dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Protocol
from uuid import UUID

from squid.core.artifacts import ArtifactMetadata, ArtifactStore
from squid.core.attachments.models import Attachment
from squid.core.media.domain.models import IMAGE_CONTENT_TYPES, VIDEO_CONTENT_TYPES
from squid.core.unit_of_work import UnitOfWork, UnitOfWorkFactory


def preview_type(filename: str) -> str | None:
    kind = mimetypes.guess_file_type(filename)[0]
    return kind if kind in IMAGE_CONTENT_TYPES | VIDEO_CONTENT_TYPES else None


@dataclass(frozen=True, slots=True)
class Original:
    id: UUID
    filename: str
    content_type: str
    byte_size: int
    sha256: str
    source_message_id: int | None = None
    source_attachment_id: int | None = None

    @property
    def object_key(self) -> str:
        return f"attachments/{self.id}/{self.sha256}"

    def check_source(self, path: Path) -> None:
        with path.open("rb") as source:
            if (
                path.stat().st_size != self.byte_size
                or hashlib.file_digest(source, "sha256").hexdigest() != self.sha256
            ):
                msg = f"Original does not match expected bytes for {self.id}"
                raise ValueError(msg)


class AttachmentRepository(Protocol):
    async def reserve(self, original: Original) -> bool: ...
    async def get(self, identity: UUID) -> Attachment | None: ...


class AttachmentUnitOfWork(UnitOfWork, Protocol):
    @property
    def attachments(self) -> AttachmentRepository: ...


class AttachmentService:
    def __init__(self, factory: UnitOfWorkFactory[AttachmentUnitOfWork], store: ArtifactStore):
        self._factory = factory
        self._store = store

    async def retain(self, original: Original, path: Path) -> bool:
        """Publish after readback. A retry of a committed original only verifies it."""
        await asyncio.to_thread(original.check_source, path)
        # Reserve the UUID until the object is verified. A failed transaction leaves
        # a deterministic key that a retry can safely replace.
        async with self._factory() as uow:
            created = await uow.attachments.reserve(original)
            if created:
                await self._store.put_path(
                    original.object_key, path, content_type=original.content_type, max_bytes=original.byte_size
                )
            await self._verify(await uow.attachments.get(original.id), original)
            await uow.commit()
            return created

    async def verify(self, original: Original) -> None:
        async with self._factory() as uow:
            row = await uow.attachments.get(original.id)
        await self._verify(row, original)

    async def _verify(self, row: Attachment | None, original: Original) -> None:
        if (
            row is None
            or row.object_key != original.object_key
            or any(getattr(row, key) != value for key, value in asdict(original).items())
        ):
            msg = f"Missing or conflicting attachment metadata for {original.id}"
            raise ValueError(msg)
        with TemporaryDirectory() as directory:
            stored = await self._store.get_path(row.object_key, Path(directory) / "original", max_bytes=row.byte_size)
        if stored != ArtifactMetadata(row.byte_size, row.sha256):
            msg = f"Missing or corrupt original for {original.id}"
            raise ValueError(msg)

    async def read(self, identity: str, filename: str, *, limit: int = 100_000_000) -> bytes:
        async with self._factory() as uow:
            row = await uow.attachments.get(UUID(identity))
        if row is None or row.filename != filename or row.byte_size > min(limit, 100_000_000):
            msg = "Original unavailable or exceeds preview limit"
            raise ValueError(msg)
        data = await self._store.get(row.object_key, max_bytes=row.byte_size)
        if data is None or len(data) != row.byte_size or hashlib.sha256(data).hexdigest() != row.sha256:
            msg = "Stored original does not match the attachment"
            raise ValueError(msg)
        return data
