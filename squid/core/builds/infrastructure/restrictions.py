"""Repository for official restriction metadata."""

from collections.abc import Callable
from typing import cast

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from squid.core.builds.application import RestrictionDefinition
from squid.core.builds.domain import RestrictionTypeLiteral
from squid.core.builds.domain.tags import normalize_tag_name
from squid.core.builds.errors import AliasAlreadyAddedError, AliasInUseError
from squid.core.tags.models import TagAlias, TagDefinition


class PostgresRestrictionRepository:
    """Convert official tag rows into restriction application values."""

    def __init__(self, active_session: Callable[[], AsyncSession]):
        self._active_session = active_session

    async def fetch_all_restrictions(self) -> list[RestrictionDefinition]:
        session = self._active_session()
        rows = (
            await session.scalars(
                select(TagDefinition)
                .where(
                    TagDefinition.authority == "official",
                    TagDefinition.semantic_kind == "restriction",
                    TagDefinition.moderation_status == "approved",
                )
                .order_by(TagDefinition.normalized_name)
            )
        ).all()
        return [
            RestrictionDefinition(
                row.display_name,
                cast(RestrictionTypeLiteral | None, row.restriction_type),
            )
            for row in rows
        ]

    async def lock_alias(self, alias: str) -> None:
        await self._active_session().execute(
            select(
                func.pg_advisory_xact_lock(func.hashtextextended("restriction-alias:" + normalize_tag_name(alias), 0))
            )
        )

    async def has_alias(self, tag_id: int, alias: str) -> bool:
        return (
            await self._active_session().scalar(
                select(TagAlias.tag_id).where(
                    TagAlias.tag_id == tag_id, TagAlias.normalized_alias == normalize_tag_name(alias)
                )
            )
            is not None
        )

    async def replace_alias(self, restriction: str, alias: str, expected: bool, replacement: bool) -> bool:
        session = self._active_session()
        await self.lock_alias(alias)
        restriction_id = await get_restriction_id(session, restriction)
        if restriction_id is None:
            return False
        definition = await session.get(TagDefinition, restriction_id, with_for_update=True)
        assert definition is not None
        normalized = normalize_tag_name(alias)
        rows = (
            await session.scalars(select(TagAlias).where(TagAlias.normalized_alias == normalized).with_for_update())
        ).all()
        if any(row.tag_id != restriction_id for row in rows):
            return False
        row = next(iter(rows), None)
        if (row is not None) != expected:
            return False
        if replacement and row is None:
            holder_id = await get_restriction_id(session, alias)
            if holder_id == restriction_id:
                raise AliasAlreadyAddedError(alias, restriction_id)
            if holder_id is not None:
                raise AliasInUseError(alias, holder_id)
            session.add(TagAlias(definition=definition, alias=alias.strip(), normalized_alias=normalized))
            definition.revision += 1
            await session.flush()
        elif not replacement and row is not None:
            await session.delete(row)
            definition.revision += 1
            await session.flush()
        return True


async def get_restriction_id(session: AsyncSession, name_or_alias: str) -> int | None:
    """Resolve an official restriction name or alias to one ID.

    Return None if missing or ambiguous. This lookup does not filter moderation
    status; use fetch_all_restrictions for the approved list.
    """
    normalized = normalize_tag_name(name_or_alias)
    statement = (
        select(TagDefinition.id)
        .outerjoin(TagAlias, TagAlias.tag_id == TagDefinition.id)
        .where(
            TagDefinition.authority == "official",
            TagDefinition.semantic_kind == "restriction",
            or_(
                TagDefinition.normalized_name == normalized,
                TagAlias.normalized_alias == normalized,
            ),
        )
    )
    rows = tuple((await session.scalars(statement)).unique().all())
    return rows[0] if len(rows) == 1 else None
