"""SQLAlchemy repository for stored Discord messages."""

from collections.abc import Callable, Sequence
from typing import Any, cast

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import CursorResult
from sqlalchemy.ext.asyncio import AsyncSession
from whenever import Instant

from squid.core.messages.domain import MessageSnapshot
from squid.core.messages.models import Message
from squid.core.settings.infrastructure.repository import ensure_server_settings


class PostgresMessageRepository:
    """Read and update stored messages in the caller's transaction."""

    def __init__(self, active_session: Callable[[], AsyncSession]) -> None:
        self._active_session = active_session

    async def upsert_snapshot(self, snapshot: MessageSnapshot) -> None:
        """Insert or refresh the canonical row for one Discord message.

        `observed_at` is only set on insert: it records when the bot first saw the
        message, which a later sighting must not overwrite.
        """
        assert snapshot.author_id is not None, "A message must record its author."
        statement = (
            pg_insert(Message)
            .values(
                id=snapshot.id,
                guild_id=snapshot.guild_id,
                channel_id=snapshot.channel_id,
                author_id=snapshot.author_id,
                content=snapshot.content,
                created_at=snapshot.created_at,
                observed_at=Instant.now(),
            )
            .on_conflict_do_update(
                index_elements=[Message.id],
                set_={
                    "guild_id": snapshot.guild_id,
                    "channel_id": snapshot.channel_id,
                    "author_id": snapshot.author_id,
                    "content": snapshot.content,
                    "created_at": snapshot.created_at,
                },
            )
        )
        session = self._active_session()
        await ensure_server_settings(session, (snapshot.guild_id,))
        await session.scalar(statement.returning(Message), execution_options={"populate_existing": True})

    async def record_edit(self, message_id: int, content: str | None, edited_at: Instant) -> bool:
        """Refresh stored content, reporting whether the message was known."""
        statement = update(Message).where(Message.id == message_id).values(content=content, edited_at=edited_at)
        session = self._active_session()
        result = cast(CursorResult[Any], await session.execute(statement))
        return bool(result.rowcount)

    async def refresh_content(self, message_id: int, content: str | None, edited_at: Instant | None) -> bool:
        """Store content read from Discord if it differs, reporting whether a row changed.

        A None `edited_at` keeps the stored edit time, since Discord reports no edit.
        """
        statement = (
            update(Message)
            .where(Message.id == message_id, Message.content.is_distinct_from(content))
            .values(
                content=content,
                edited_at=Message.edited_at if edited_at is None else edited_at,
            )
        )
        session = self._active_session()
        result = cast(CursorResult[Any], await session.execute(statement))
        return bool(result.rowcount)

    async def mark_deleted(self, message_ids: Sequence[int], deleted_at: Instant) -> bool:
        """Preserve the first deletion time, ignoring unknown messages."""
        if len(message_ids) == 1:
            target = Message.id == message_ids[0]
        else:
            # Overlapping purges and starboard cleanup must lock rows in the same order.
            pending = (
                select(Message.id)
                .where(Message.id.in_(message_ids), Message.deleted_at.is_(None))
                .order_by(Message.id)
                .with_for_update()
            )
            target = Message.id.in_(pending)
        statement = (
            update(Message)
            .where(target, Message.deleted_at.is_(None))
            .values(deleted_at=deleted_at)
            .returning(Message.id)
        )
        return await self._active_session().scalar(statement) is not None

    async def get(self, message_id: int) -> Message | None:
        session = self._active_session()
        return await session.scalar(select(Message).where(Message.id == message_id))
