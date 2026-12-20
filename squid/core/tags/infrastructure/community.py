"""Publish definitions in the transaction that publishes their first build."""

from uuid import uuid4

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from squid.core.builds.domain.community import CommunityTag
from squid.core.builds.domain.tags import normalize_tag_name
from squid.core.builds.models import Build
from squid.core.errors import ConflictError
from squid.core.tags.domain import TagAuthority, TagModerationStatus, TagSemanticKind, TagValueType
from squid.core.tags.models import TagAlias, TagAssignment, TagDefinition


async def lock_community_names(session: AsyncSession) -> None:
    # Creation and renaming share a namespace with aliases. Hold the lock through commit.
    await session.execute(select(func.pg_advisory_xact_lock(func.hashtextextended("community tag names", 0))))


async def matching_tag(session: AsyncSession, name: str) -> TagDefinition | None:
    key = normalize_tag_name(name)
    matches = (
        await session.scalars(
            select(TagDefinition)
            .where(
                ~TagDefinition.withdrawn,
                TagDefinition.moderation_status.in_([TagModerationStatus.APPROVED, TagModerationStatus.ARCHIVED]),
                or_(TagDefinition.normalized_name == key, TagDefinition.aliases.any(TagAlias.normalized_alias == key)),
            )
            .order_by(TagDefinition.moderation_status, TagDefinition.id)
        )
    ).all()
    active = [tag for tag in matches if tag.moderation_status == TagModerationStatus.APPROVED]
    if len(active) > 1 or (matches and not active):
        raise ConflictError
    return next(iter(active), None)


async def publish_community_tags(session: AsyncSession, build: Build, author: int | None) -> list[TagAssignment]:
    tags = CommunityTag.read(build.extra_info.get("new_community_tags", []))
    if not tags:
        return []
    await lock_community_names(session)
    assigned = {assignment.definition.id for assignment in build.tags}
    additions = []
    for tag in tags:
        definition = await matching_tag(session, tag.name)
        if definition is None:
            definition = TagDefinition(
                stable_key=f"community_{uuid4().hex}",
                display_name=tag.name,
                description=tag.description,
                authority=TagAuthority.USER,
                semantic_kind=TagSemanticKind.SHOWCASE,
                value_type=TagValueType.NONE,
                moderation_status=TagModerationStatus.APPROVED,
                created_by_account_id=author,
            )
            session.add(definition)
            await session.flush([definition])
        elif not definition.is_community or definition.description != tag.description:
            # A concurrent creation must never silently change the intended meaning.
            msg = "This name is taken. Select the existing tag or choose a more specific name."
            raise ConflictError(msg)
        if definition.id not in assigned:
            additions.append(TagAssignment(definition, created_by_account_id=author))
            assigned.add(definition.id)
    return additions
