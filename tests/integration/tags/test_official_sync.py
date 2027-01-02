"""Deploys make the database's official tags match git's declarations."""

from dataclasses import replace

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import selectinload

from squid.core.errors import DataIntegrityError
from squid.core.tags.domain import TagAuthority, TagModerationStatus, TagSemanticKind, TagValueType
from squid.core.tags.domain.official import OfficialTags
from squid.core.tags.infrastructure.official import export_official_tags, sync_official_tags
from squid.core.tags.models import TagDefinition
from squid.core.tags.official import OFFICIAL_TAGS


async def test_sync_writes_declarations_once(migrated_session_factory: async_sessionmaker[AsyncSession]) -> None:
    async with migrated_session_factory.begin() as session:
        assert (await sync_official_tags(session, OFFICIAL_TAGS)).applied
    async with migrated_session_factory.begin() as session:
        assert not (await sync_official_tags(session, OFFICIAL_TAGS)).applied
        exported = {tag.key: tag for tag in await export_official_tags(session)}

    for declared in OFFICIAL_TAGS:
        # Record and block kinds, incompatible tags, family and translated descriptions, block rules, traits,
        # expansion kinds and orientations live in git.
        assert exported[declared.key] == replace(
            declared,
            record_kinds=None,
            block_kinds=None,
            incompatible=(),
            family=None,
            translated_descriptions=(),
            blocks=None,
            traits=frozenset(),
            expansion=None,
            orientation=None,
        )


async def test_sync_updates_and_retires_tags(migrated_session_factory: async_sessionmaker[AsyncSession]) -> None:
    async with migrated_session_factory.begin() as session:
        await sync_official_tags(session, OFFICIAL_TAGS)
        staff_alias = "a staff alias"
        tag_id = await session.scalar(select(TagDefinition.id).where(TagDefinition.stable_key == "iris"))
        await session.execute(
            text("INSERT INTO tag_aliases (tag_id, alias, normalized_alias) VALUES (:id, :alias, :alias)"),
            {"id": tag_id, "alias": staff_alias},
        )

    changed = OfficialTags(
        replace(tag, name="Iris Door", rank=50)
        if tag.key == "iris"
        else replace(tag, archived=tag.archived or tag.key == "onion")
        for tag in OFFICIAL_TAGS
    )
    async with migrated_session_factory.begin() as session:
        await session.execute(text("DELETE FROM search_projection_queue"))
        assert (await sync_official_tags(session, changed)).applied
        queued = await session.scalars(text("SELECT source_key FROM search_projection_queue"))
        edited = await session.scalars(select(TagDefinition.id).where(TagDefinition.stable_key.in_(("iris", "onion"))))
        assert set(queued) == {f"tag:{id_}" for id_ in edited}
        rows = {
            row.stable_key: row
            for row in await session.scalars(select(TagDefinition).options(selectinload(TagDefinition.aliases)))
        }

    assert (rows["iris"].display_name, rows["iris"].title_rank) == ("Iris Door", 50)
    assert staff_alias in rows["iris"].alias_names
    assert rows["onion"].moderation_status is TagModerationStatus.ARCHIVED
    assert rows["onion"].archived_at is not None


async def test_sync_makes_a_community_tag_official(migrated_session_factory: async_sessionmaker[AsyncSession]) -> None:
    async with migrated_session_factory.begin() as session:
        community = TagDefinition(
            stable_key="no_redstone_blocks",
            display_name="No Redstone Blocks",
            authority=TagAuthority.USER,
            semantic_kind=TagSemanticKind.RESTRICTION,
            restriction_type="component",
            value_type=TagValueType.NONE,
            moderation_status=TagModerationStatus.APPROVED,
        )
        session.add(community)
        await session.flush()
        tag_id, slug = community.id, community.slug
    async with migrated_session_factory.begin() as session:
        await sync_official_tags(session, OFFICIAL_TAGS)
        row = await session.scalar(select(TagDefinition).where(TagDefinition.stable_key == "no_redstone_blocks"))
        assert row is not None
        assert (row.id, row.slug, row.authority) == (tag_id, slug, TagAuthority.OFFICIAL)


async def test_sync_refuses_undeclared_official_tags(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with migrated_session_factory.begin() as session:
        await session.execute(
            text("""
                INSERT INTO tag_definitions (stable_key, display_name, normalized_name, authority, semantic_kind,
                                             value_type, moderation_status, render_template)
                VALUES ('unknown_pattern', 'Unknown Pattern', 'unknown pattern',
                        'official', 'pattern', 'none', 'approved', '{name}')
            """)
        )
    async with migrated_session_factory() as session:
        with pytest.raises(DataIntegrityError) as caught:
            await sync_official_tags(session, OFFICIAL_TAGS)

    assert caught.value.context["keys"] == ["unknown_pattern"]
