"""Private attachment metadata bound to the current transaction."""

from collections.abc import Callable
from dataclasses import asdict
from uuid import UUID

from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from squid.core.attachments.models import Attachment
from squid.core.attachments.service import Original


class PostgresAttachmentRepository:
    def __init__(self, active_session: Callable[[], AsyncSession]):
        self._active_session = active_session

    async def reserve(self, original: Original) -> bool:
        created = await self._active_session().scalar(
            insert(Attachment)
            .values(**asdict(original), object_key=original.object_key)
            .on_conflict_do_nothing(index_elements=[Attachment.id])
            .returning(Attachment.id)
        )
        return created is not None

    async def get(self, identity: UUID) -> Attachment | None:
        return await self._active_session().get(Attachment, identity)
