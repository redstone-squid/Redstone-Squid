"""Group records that differ only in their restrictions or release."""

from collections.abc import Collection, Hashable
from dataclasses import dataclass

from sqlalchemy import BigInteger, ColumnElement, Text, cast, false, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from squid.core.records.application.doors.live import DoorRecordQuery
from squid.core.records.domain.models import RecordRelease
from squid.core.records.models import DoorRegionQuery, MultiSizeRecord
from squid.core.records.timeline_models import RecordCategory, TimelineTitle
from squid.core.search.domain import RecordReference
from squid.core.search.models import SearchDocument
from squid.core.tags.models import TagDefinition
from squid.core.versions.models import Version

# Read from the key, because reading what a document shows is slow for a search that matches most of them.
_TITLE_ID = cast(func.substring(SearchDocument.source_key, "[0-9]+"), BigInteger)
_SHAPE = (
    RecordCategory.build_kind,
    RecordCategory.edition,
    RecordCategory.orientation,
    RecordCategory.trapdoor,
    RecordCategory.door_size,
    RecordCategory.extender_length,
    RecordCategory.type_ids,
    RecordCategory.type_names,
)
"""What categories of one family share. A trapdoor's restriction is its door type, so it sets families apart."""


@dataclass(frozen=True, slots=True)
class FamilyMember:
    """A record document's family, and how plain a version of it the document is."""

    family: Hashable
    restrictions: int
    all_time: bool
    release: RecordRelease | None = None
    """The release of a record over many sizes, whose document leaves it out."""


async def family_members(session: AsyncSession, document_ids: Collection[int]) -> dict[int, FamilyMember]:
    """Find the families of the records among `document_ids`. Other documents have none."""
    if not document_ids:
        return {}
    records = await session.execute(
        select(
            SearchDocument.id,
            SearchDocument.source_key,
            TimelineTitle.base_title,
            RecordCategory.restriction_ids,
            *_SHAPE,
        )
        .join(TimelineTitle, TimelineTitle.id == _TITLE_ID)
        .join(RecordCategory, RecordCategory.id == TimelineTitle.category_id)
        .where(SearchDocument.id.in_(document_ids), SearchDocument.resource_kind == "record")
    )
    members = {
        id_: FamilyMember(
            (criterion, *(tuple(value) if isinstance(value, list) else value for value in shape)),
            len(restrictions),
            "@" not in key,
        )
        for id_, key, criterion, restrictions, *shape in records
    }
    trapdoor_id = await session.scalar(TagDefinition.trapdoor_id())
    spans = await session.execute(
        select(SearchDocument.id, MultiSizeRecord, DoorRegionQuery.identity_document, Version)
        .join(MultiSizeRecord, cast(MultiSizeRecord.id, Text) == SearchDocument.source_key)
        .join(DoorRegionQuery, DoorRegionQuery.id == MultiSizeRecord.query_id)
        .outerjoin(Version, Version.id == MultiSizeRecord.version_id)
        .where(SearchDocument.id.in_(document_ids), SearchDocument.resource_kind == "span")
    )
    for id_, span, identity, version in spans:
        query = DoorRecordQuery.model_validate(identity)
        members[id_] = FamilyMember(
            (
                query.criterion,
                query.edition,
                query.orientation,
                trapdoor_id in query.restriction_ids,
                query.type_ids,
                span.shape,
                span.size,
                span.depth,
            ),
            len(query.restriction_ids),
            span.version_id is None,
            None if span.version_id is None else RecordRelease.from_version(version.id, version.release),
        )
    return members


async def count_families(session: AsyncSession, predicate: ColumnElement[bool]) -> int:
    """Count the families of the records that match `predicate`."""
    records = (
        select(TimelineTitle.base_title, *_SHAPE)
        .select_from(SearchDocument)
        .join(TimelineTitle, TimelineTitle.id == _TITLE_ID)
        .join(RecordCategory, RecordCategory.id == TimelineTitle.category_id)
        .where(predicate, SearchDocument.resource_kind == "record")
        .distinct()
        .subquery()
    )
    spans = await session.scalars(select(SearchDocument.id).where(predicate, SearchDocument.resource_kind == "span"))
    members = await family_members(session, spans.all())
    found = await session.scalar(select(func.count()).select_from(records))
    return (found or 0) + len({member.family for member in members.values()})


async def in_family_of(session: AsyncSession, record: RecordReference) -> ColumnElement[bool]:
    """Match the documents of `record`'s family, including its own. An unknown record has none."""
    document = SearchDocument
    if record.kind == "span":
        span = await session.get(MultiSizeRecord, record.id)
        if span is None:
            return false()
        same_sizes = select(cast(MultiSizeRecord.id, Text)).where(
            MultiSizeRecord.shape == span.shape,
            MultiSizeRecord.size.is_not_distinct_from(span.size),
            MultiSizeRecord.depth == span.depth,
        )
        ids = await session.scalars(
            select(document.id).where(document.resource_kind == "span", document.source_key.in_(same_sizes))
        )
        members = await family_members(session, ids.all())
        own = await session.scalar(
            select(document.id).where(document.resource_kind == "span", document.source_key == str(record.id))
        )
        if own is None or own not in members:
            return false()
        return document.id.in_([id_ for id_, member in members.items() if member.family == members[own].family])
    row = (
        await session.execute(
            select(TimelineTitle.base_title, *_SHAPE)
            .join(RecordCategory, RecordCategory.id == TimelineTitle.category_id)
            .where(TimelineTitle.id == record.id)
        )
    ).one_or_none()
    if row is None:
        return false()
    criterion, *shape = row
    titles = (
        select(TimelineTitle.id)
        .join(RecordCategory, RecordCategory.id == TimelineTitle.category_id)
        .where(
            TimelineTitle.base_title == criterion,
            *(column.is_not_distinct_from(value) for column, value in zip(_SHAPE, shape, strict=True)),
        )
    )
    return (document.resource_kind == "record") & _TITLE_ID.in_(titles)
