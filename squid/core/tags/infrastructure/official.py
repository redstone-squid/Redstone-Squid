"""Apply the official tags git declares to the database, and export the database's for review.

Run after migrations on every deploy:

    python -m squid.core.tags.infrastructure.official sync

A sync compares the declarations' revision with the last one applied, and does nothing when they
match. Otherwise it writes each declared tag's definition, translations, applicability and
implications, adds missing declared aliases, and queues every build for reprojection so stored
titles follow the new definitions. Changed implications also queue a recompute of every record.

A community tag with a declared key becomes official and keeps its builds.

The sync refuses to run while the database holds an official tag that git does not declare,
because git would then silently stop owning it. `export` prints the database's official tags as
declarations, to adopt them into `squid.core.tags.official`.
"""

import argparse
import asyncio
import sys
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, fields
from enum import Enum

from sqlalchemy import delete, insert, select, text, tuple_
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from whenever import Instant

import squid.core.persistence.model_registry  # noqa: F401 - a flush needs every mapped table
from squid.config import load_database_config
from squid.core.builds.domain.models import BuildKind
from squid.core.errors import DataIntegrityError
from squid.core.persistence.engine import DatabaseEngine
from squid.core.tags.domain import TagAuthority, TagModerationStatus, TagSemanticKind
from squid.core.tags.domain.official import Implication, OfficialTag, OfficialTags
from squid.core.tags.models import (
    OfficialTagSync,
    TagAlias,
    TagApplicability,
    TagDefinition,
    TagImplication,
    TagTranslation,
)
from squid.core.tags.official import OFFICIAL_TAGS


@dataclass(frozen=True, slots=True)
class SyncResult:
    revision: str
    applied: bool


async def sync_official_tags(session: AsyncSession, tags: OfficialTags) -> SyncResult:
    """Make the database's official tags match `tags`. The caller commits.

    Raises:
        DataIntegrityError: The database has official tags that `tags` does not declare.
    """
    await session.execute(select(text("pg_advisory_xact_lock(hashtextextended('official-tag-sync', 0))")))
    latest = await session.scalar(select(OfficialTagSync.revision).order_by(OfficialTagSync.created_at.desc()))
    if latest == tags.revision:
        return SyncResult(tags.revision, applied=False)

    keys = {tag.key for tag in tags}
    rows = {row.stable_key: row for row in await _official_rows(session)}
    if undeclared := sorted(rows.keys() - keys):
        msg = "The database has official tags that git does not declare; export and declare them first."
        raise DataIntegrityError(msg, context={"keys": undeclared})

    community = select(TagDefinition).where(
        TagDefinition.authority == TagAuthority.USER, TagDefinition.stable_key.in_(keys)
    )
    rows |= {row.stable_key: row for row in await session.scalars(community)}
    now = Instant.now()
    for tag in tags:
        row = rows.get(tag.key)
        if row is None:
            row = rows[tag.key] = TagDefinition(
                stable_key=tag.key,
                display_name=tag.name,
                authority=TagAuthority.OFFICIAL,
                semantic_kind=tag.kind,
                value_type=tag.value_type,
                moderation_status=TagModerationStatus.APPROVED,
            )
            session.add(row)
        _apply_definition(row, tag, now)
    await session.flush()

    ids = {key: row.id for key, row in rows.items()}
    declared = [ids[tag.key] for tag in tags]
    await session.execute(delete(TagTranslation).where(TagTranslation.tag_id.in_(declared)))
    await session.execute(delete(TagApplicability).where(TagApplicability.tag_id.in_(declared)))
    await _insert(
        session,
        TagTranslation,
        [
            {"tag_id": ids[tag.key], "locale": locale, "label": label}
            for tag in tags
            for locale, label in tag.translations
        ],
    )
    await _insert(
        session,
        TagApplicability,
        [{"tag_id": ids[tag.key], "build_kind": kind} for tag in tags for kind in tag.applies_to],
    )
    await _sync_implications(session, tags, ids)
    aliases = select(TagAlias.tag_id, TagAlias.normalized_alias).where(TagAlias.tag_id.in_(declared))
    existing_aliases = {(tag_id, alias) for tag_id, alias in await session.execute(aliases)}
    await _insert(
        session,
        TagAlias,
        [
            {"tag_id": ids[tag.key], "alias": alias, "normalized_alias": normalized}
            for tag in tags
            for alias in tag.aliases
            if (ids[tag.key], normalized := " ".join(alias.casefold().split())) not in existing_aliases
        ],
    )
    # Titles are stored on each build's search projection, so rebuild them under the new rules.
    await session.execute(
        text("SELECT public.upsert_search_projection_request('build', id::text, 'upsert') FROM builds")
    )
    # Translation-only edits leave the tag definition unchanged. Refresh the tag
    # documents too so records that read their spellings get queued.
    await session.execute(
        text("""
            SELECT public.upsert_search_projection_requests(
                'metadata', array_agg('tag:' || id), 'upsert'
            ) FROM tag_definitions WHERE authority = 'official'
        """)
    )
    # A rollback applies a revision that was synced before, which must become the newest again.
    await session.execute(
        pg_insert(OfficialTagSync)
        .values(revision=tags.revision, created_at=now)
        .on_conflict_do_update(index_elements=[OfficialTagSync.revision], set_={"created_at": now})
    )
    return SyncResult(tags.revision, applied=True)


async def _sync_implications(session: AsyncSession, tags: OfficialTags, ids: Mapping[str, int]) -> None:
    """Write only the differences, since any change to this table recomputes every record."""
    wanted = {(ids[tag.key], ids[key], kind) for tag in tags for kind in BuildKind for key in tag.implied(kind)}
    columns = (TagImplication.source_tag_id, TagImplication.target_tag_id, TagImplication.build_kind)
    declared = select(*columns).where(TagImplication.source_tag_id.in_([ids[tag.key] for tag in tags]))
    stored = {(source, target, kind) for source, target, kind in await session.execute(declared)}
    if removed := stored - wanted:
        await session.execute(delete(TagImplication).where(tuple_(*columns).in_(sorted(removed))))
    await _insert(
        session,
        TagImplication,
        [
            {"source_tag_id": source, "target_tag_id": target, "build_kind": kind}
            for source, target, kind in sorted(wanted - stored)
        ],
    )


def _apply_definition(row: TagDefinition, tag: OfficialTag, now: Instant) -> None:
    row.authority = TagAuthority.OFFICIAL
    row.display_name = tag.name
    row.normalized_name = tag.normalized_name
    row.semantic_kind = tag.kind
    row.pattern_group = tag.group
    row.restriction_type = tag.restriction
    row.value_type = tag.value_type
    row.record_operator = tag.record
    row.render_template = tag.render_template
    row.title_rank = tag.rank
    row.query_name = tag.query_name
    row.canonical_unit = tag.canonical_unit
    row.default_display_unit = tag.display_unit
    row.numeric_step = tag.numeric_step
    row.edition = tag.edition
    row.description = tag.description
    row.rules_anchor = tag.rules_anchor
    row.opposite_names = list(tag.opposite)
    row.withdrawn = False
    row.moderation_status = TagModerationStatus.ARCHIVED if tag.archived else TagModerationStatus.APPROVED
    if tag.archived:
        row.archived_at = row.archived_at or now
    else:
        row.archived_at = None


async def _insert(session: AsyncSession, model: type, values: Sequence[dict[str, object]]) -> None:
    if values:
        await session.execute(insert(model), values)


async def _official_rows(session: AsyncSession) -> Sequence[TagDefinition]:
    return (
        await session.scalars(
            select(TagDefinition)
            .where(TagDefinition.authority == TagAuthority.OFFICIAL)
            .order_by(
                TagDefinition.semantic_kind,
                TagDefinition.restriction_type,
                TagDefinition.title_rank,
                TagDefinition.stable_key,
            )
            .options(
                selectinload(TagDefinition.translations),
                selectinload(TagDefinition.aliases),
                selectinload(TagDefinition.applicabilities),
            )
        )
    ).all()


async def export_official_tags(session: AsyncSession) -> list[OfficialTag]:
    """Read the database's official tags as declarations, without what only git holds, such as block rules and traits."""
    rows = await _official_rows(session)
    keys = {row.id: row.stable_key for row in rows}
    implications: dict[int, dict[str, list[str]]] = {}
    for source, target, kind in await session.execute(
        select(TagImplication.source_tag_id, TagImplication.target_tag_id, TagImplication.build_kind).order_by(
            TagImplication.target_tag_id, TagImplication.build_kind
        )
    ):
        if source in keys and target in keys:
            implications.setdefault(source, {}).setdefault(keys[target], []).append(kind.value)
    return [
        OfficialTag(
            key=row.stable_key,
            name=row.display_name,
            kind=row.semantic_kind,
            group=row.pattern_group,
            restriction=row.restriction_type,
            rank=row.title_rank,
            record=row.record_operator,
            value_type=row.value_type,
            render_template=row.render_template,
            query_name=row.query_name,
            canonical_unit=row.canonical_unit,
            display_unit=row.default_display_unit,
            numeric_step=row.numeric_step,
            applies_to=tuple(sorted(item.build_kind for item in row.applicabilities)),
            edition=row.edition,
            description=row.description,
            rules_anchor=row.rules_anchor,
            opposite=tuple(row.opposite_names),
            aliases=tuple(sorted((alias.alias for alias in row.aliases), key=str.casefold)),
            translations=tuple(sorted((item.locale, item.label) for item in row.translations)),
            implies=tuple(
                key if len(kinds) == len(BuildKind) else Implication(key, kinds=tuple(kinds))
                for key, kinds in implications.get(row.id, {}).items()
            ),
            archived=row.moderation_status is TagModerationStatus.ARCHIVED,
        )
        for row in rows
        if row.moderation_status in {TagModerationStatus.APPROVED, TagModerationStatus.ARCHIVED}
    ]


def declaration_source(tags: Iterable[OfficialTag]) -> str:
    """Format declarations as the Python that `squid.core.tags.official` lists them in."""
    defaults = OfficialTag(key="", name="", kind=TagSemanticKind.PATTERN)
    lines = []
    for tag in tags:
        arguments = []
        for item in fields(OfficialTag):
            value = getattr(tag, item.name)
            if item.name in {"key", "name", "kind"} or value != getattr(defaults, item.name):
                arguments.append(f"{item.name}={_literal(value)}")
        lines.append(f"    OfficialTag({', '.join(arguments)}),")
    return "\n".join(lines)


def _literal(value: object) -> str:
    match value:
        case Enum():
            return f"{type(value).__name__}.{value.name}"
        case frozenset():
            return f"frozenset({{{', '.join(sorted(map(_literal, value)))}}})"
        case _:
            return repr(value)


async def _main(command: str) -> int:
    database = DatabaseEngine(load_database_config())
    try:
        async with database.async_session() as session, session.begin():
            match command:
                case "sync":
                    result = await sync_official_tags(session, OFFICIAL_TAGS)
                    state = "applied" if result.applied else "already applied"
                    print(f"Official tags revision {result.revision[:12]} {state}.")
                case "export":
                    print(declaration_source(await export_official_tags(session)))
                case _:
                    return 2
    except DataIntegrityError as error:
        print(f"{error} {error.context}", file=sys.stderr)
        return 1
    finally:
        await database.close()
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("command", choices=("sync", "export"))
    raise SystemExit(asyncio.run(_main(parser.parse_args().command)))
