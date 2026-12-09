"""SQLAlchemy adapter for bot-owned Discord posts."""

from collections.abc import Callable, Sequence
from typing import Any, cast

from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import CursorResult
from sqlalchemy.ext.asyncio import AsyncSession
from whenever import Instant

from squid.core.posts.domain import PostReference, ResourceKind, Surface
from squid.core.posts.models import DiscordPost, DiscordPostSend


class PostgresPostRepository:
    """Read and update post records in the caller's transaction."""

    def __init__(self, active_session: Callable[[], AsyncSession]) -> None:
        self._active_session = active_session

    async def start_send(
        self, *, resource_kind: ResourceKind, resource_key: str, channel_id: int, surface: Surface, generation: int
    ) -> DiscordPostSend:
        insert = pg_insert(DiscordPostSend).values(
            resource_kind=resource_kind,
            resource_key=resource_key,
            channel_id=channel_id,
            surface=surface,
            generation=generation,
        )
        statement = insert.on_conflict_do_update(
            constraint="discord_post_sends_resource_channel_key",
            set_={
                "started_at": func.now(),
                "generation": insert.excluded.generation,
                "surface": insert.excluded.surface,
            },
        ).returning(DiscordPostSend)
        return (await self._active_session().scalars(statement)).one()

    async def unfinished_sends(self, resource_kind: ResourceKind, resource_key: str) -> Sequence[DiscordPostSend]:
        return (
            await self._active_session().scalars(
                select(DiscordPostSend)
                .where(DiscordPostSend.resource_kind == resource_kind, DiscordPostSend.resource_key == resource_key)
                .order_by(DiscordPostSend.id)
            )
        ).all()

    async def discard_send(self, send_id: int) -> bool:
        deleted = await self._active_session().scalar(
            delete(DiscordPostSend).where(DiscordPostSend.id == send_id).returning(DiscordPostSend.id)
        )
        return deleted is not None

    async def record(
        self,
        *,
        message_id: int,
        channel_id: int,
        resource_kind: ResourceKind,
        resource_key: str,
        surface: Surface,
        applied_revision: int,
    ) -> None:
        """Insert a sent post, leaving an existing message ID unchanged.

        A different live post for the same resource and channel raises IntegrityError.
        """
        statement = (
            pg_insert(DiscordPost)
            .values(
                message_id=message_id,
                channel_id=channel_id,
                resource_kind=resource_kind,
                resource_key=resource_key,
                surface=surface,
                applied_revision=applied_revision,
                posted_at=Instant.now(),
            )
            .on_conflict_do_nothing(index_elements=[DiscordPost.message_id])
        )
        session = self._active_session()
        await session.execute(statement)

    async def list_for_resource(self, resource_kind: ResourceKind, resource_key: str) -> Sequence[DiscordPost]:
        statement = (
            select(DiscordPost)
            .where(
                DiscordPost.resource_kind == resource_kind,
                DiscordPost.resource_key == resource_key,
            )
            .order_by(DiscordPost.channel_id)
        )
        session = self._active_session()
        return (await session.scalars(statement)).all()

    async def resolve(self, message_id: int) -> PostReference | None:
        statement = select(DiscordPost).where(DiscordPost.message_id == message_id)
        session = self._active_session()
        row = await session.scalar(statement)
        if row is None:
            return None
        return PostReference(
            message_id=row.message_id,
            resource_kind=row.resource_kind,
            resource_key=row.resource_key,
            surface=row.surface,
        )

    async def mark_rendered(self, message_id: int, applied_revision: int) -> None:
        """Record a newer rendered revision and its timestamp."""
        statement = (
            update(DiscordPost)
            .where(
                DiscordPost.message_id == message_id,
                DiscordPost.applied_revision < applied_revision,
            )
            .values(applied_revision=applied_revision, rendered_at=Instant.now())
        )
        session = self._active_session()
        await session.execute(statement)

    async def mark_applied(self, resource_kind: ResourceKind, resource_key: str, generation: int) -> None:
        statement = (
            update(DiscordPost)
            .where(
                DiscordPost.resource_kind == resource_kind,
                DiscordPost.resource_key == resource_key,
                DiscordPost.applied_revision < generation,
            )
            .values(applied_revision=generation, rendered_at=Instant.now())
        )
        session = self._active_session()
        await session.execute(statement)

    async def suppress(self, message_id: int) -> bool:
        """Mark a live post as suppressed, returning True if it changed."""
        statement = (
            update(DiscordPost)
            .where(DiscordPost.message_id == message_id, DiscordPost.suppressed_at.is_(None))
            .values(suppressed_at=Instant.now())
        )
        session = self._active_session()
        result = cast(CursorResult[Any], await session.execute(statement))
        return bool(result.rowcount)

    async def forget(self, message_id: int) -> None:
        session = self._active_session()
        await session.execute(delete(DiscordPost).where(DiscordPost.message_id == message_id))
