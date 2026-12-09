"""Ordered collections of public catalogue items."""

from collections import defaultdict
from collections.abc import Callable, Sequence
from uuid import UUID

from sqlalchemy import Select, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from squid.core.accounts.infrastructure.attribution import public_account_ids
from squid.core.accounts.models import Account, AccountProfile
from squid.core.builds.domain.models import BuildStatus
from squid.core.builds.infrastructure.repository import BuildRepository
from squid.core.builds.models import Build
from squid.core.collections.models import Collection, CollectionEntry, CollectionVisibility
from squid.core.collections.service import (
    CatalogueTarget,
    CollectionItem,
    CollectionSummary,
    CollectionTarget,
    CreatorTarget,
)
from squid.core.errors import ConflictError, ErrorCode, NotFoundError
from squid.core.records.infrastructure.reads import TimelineCurrent, TimelineOutcomeBuild, title_definitions
from squid.core.tags.domain.models import TagModerationStatus
from squid.core.tags.models import TagDefinition


async def resolve_entries(session: AsyncSession, entries: Sequence[CollectionEntry]) -> tuple[CollectionItem, ...]:
    """Resolve each kind in batches. Unpublished targets retain only the curator's note."""
    build_ids = {row.build_id for row in entries if row.build_id is not None}
    builds = await BuildRepository(lambda: session).get_public_mentions(tuple(build_ids))
    build_names = {build.build_id: build.catalogue_name.inline for build in builds}
    record_ids = {row.record_id for row in entries if row.record_id is not None}
    records = await title_definitions(session, record_ids)
    holders: dict[int, list[int]] = defaultdict(list)
    if records:
        for record_id, build_id in await session.execute(
            select(TimelineCurrent.title_id, TimelineOutcomeBuild.build_id)
            .join(TimelineOutcomeBuild, TimelineOutcomeBuild.outcome_id == TimelineCurrent.outcome_id)
            .join(Build, Build.id == TimelineOutcomeBuild.build_id)
            .where(
                TimelineCurrent.title_id.in_(records.keys()),
                TimelineCurrent.releases.is_(None),
                TimelineOutcomeBuild.tied.is_(False),
                Build.submission_status == BuildStatus.APPROVED,
            )
            .order_by(TimelineOutcomeBuild.build_id)
        ):
            holders[record_id].append(build_id)
    tag_ids = {row.tag_id for row in entries if row.tag_id is not None}
    tags = (
        {
            key: name
            for key, name in await session.execute(
                select(TagDefinition.id, TagDefinition.display_name).where(
                    TagDefinition.id.in_(tag_ids),
                    TagDefinition.withdrawn.is_(False),
                    TagDefinition.moderation_status == TagModerationStatus.APPROVED,
                )
            )
        }
        if tag_ids
        else {}
    )
    creator_ids = {row.creator_id for row in entries if row.creator_id is not None}
    creators = (
        {
            key: (public_id, name)
            for key, public_id, name in await session.execute(
                select(Account.id, Account.public_account_id, AccountProfile.display_name)
                .outerjoin(AccountProfile, AccountProfile.account_id == Account.id)
                .where(Account.id.in_(creator_ids), Account.deleted_at.is_(None), AccountProfile.hidden.is_not(True))
            )
        }
        if creator_ids
        else {}
    )
    items = []
    for row in entries:
        target: CatalogueTarget | CreatorTarget | None = None
        name = None
        holder_ids = ()
        if row.build_id is not None and row.build_id in build_names:
            target = CatalogueTarget(kind="build", id=row.build_id)
            name = build_names[row.build_id]
        elif row.record_id is not None and row.record_id in records:
            title, definition = records[row.record_id]
            target = CatalogueTarget(kind="record", id=row.record_id)
            name = definition.name_for_category(title.category.identity, title.base_title).inline
            holder_ids = tuple(holders[row.record_id])
        elif row.tag_id is not None and row.tag_id in tags:
            target = CatalogueTarget(kind="tag", id=row.tag_id)
            name = tags[row.tag_id]
        elif row.creator_id is not None and row.creator_id in creators:
            public_id, name = creators[row.creator_id]
            target = CreatorTarget(kind="creator", id=public_id)
        items.append(CollectionItem(row.id, row.note, target, name, holder_ids))
    return tuple(items)


class PostgresCollectionRepository:
    def __init__(self, session: Callable[[], AsyncSession]):
        self._session = session

    async def lock_owner_and_count(self, owner: int) -> int:
        session = self._session()
        await session.execute(select(Account.id).where(Account.id == owner).with_for_update())
        return (
            await session.execute(
                select(func.count()).select_from(Collection).where(Collection.owner_account_id == owner)
            )
        ).scalar_one()

    def add(self, collection: Collection) -> None:
        self._session().add(collection)

    async def delete(self, row: Collection) -> None:
        await self._session().delete(row)

    async def remove_entry(self, collection: Collection, entry: CollectionEntry) -> None:
        # Cascades and explicit removals share a trigger that advances the parent revision.
        session = self._session()
        await session.delete(entry)
        await session.flush()
        await session.refresh(collection, ["revision", "updated_at"])

    async def list_owned(self, owner: int, offset: int, limit: int) -> tuple[CollectionSummary, ...]:
        return await self._list(select(Collection).where(Collection.owner_account_id == owner), offset, limit)

    async def list_public(self, owner: UUID, offset: int, limit: int) -> tuple[CollectionSummary, ...]:
        ids = public_account_ids()
        statement = (
            select(Collection)
            .join(Account, Account.id == Collection.owner_account_id)
            .join(ids, ids.c.account_id == Account.id)
            .outerjoin(AccountProfile, AccountProfile.account_id == Account.id)
            .where(
                ids.c.public_id == owner,
                Account.deleted_at.is_(None),
                AccountProfile.hidden.is_not(True),
                Collection.visibility == CollectionVisibility.PUBLIC,
            )
        )
        return await self._list(statement, offset, limit)

    async def _list(self, statement: Select[Collection], offset: int, limit: int) -> tuple[CollectionSummary, ...]:
        rows = await self._session().scalars(
            statement.order_by(Collection.created_at.desc(), Collection.id).offset(offset).limit(limit)
        )
        return tuple(CollectionSummary(row.id, row.title, row.visibility, row.revision) for row in rows)

    async def get(self, collection_id: UUID, *, editing: bool) -> Collection | None:
        return await self._session().get(Collection, collection_id, with_for_update={"read": not editing})

    async def entries(self, collection_id: UUID) -> list[CollectionEntry]:
        return list(
            await self._session().scalars(
                select(CollectionEntry)
                .where(CollectionEntry.collection_id == collection_id)
                .order_by(CollectionEntry.position)
            )
        )

    async def resolve(self, entries: Sequence[CollectionEntry]) -> tuple[CollectionItem, ...]:
        return await resolve_entries(self._session(), entries)

    async def append(
        self, collection_id: UUID, position: int, target: CollectionTarget, note: str | None
    ) -> CollectionEntry:
        entry = CollectionEntry(collection_id=collection_id, position=position, note=note)
        match target:
            case CreatorTarget():
                ids = public_account_ids()
                entry.creator_id = await self._session().scalar(
                    select(ids.c.account_id).where(ids.c.public_id == target.id)
                )
            case CatalogueTarget(kind="build"):
                entry.build_id = target.id
            case CatalogueTarget(kind="record"):
                entry.record_id = target.id
            case CatalogueTarget(kind="tag"):
                entry.tag_id = target.id
        if (await self.resolve([entry]))[0].target is None:
            raise NotFoundError
        target_column = getattr(CollectionEntry, f"{target.kind}_id")
        identifier = getattr(entry, f"{target.kind}_id")
        duplicate = (
            select(CollectionEntry.id)
            .where(CollectionEntry.collection_id == collection_id, target_column == identifier)
            .limit(1)
        )
        if await self._session().scalar(duplicate) is not None:
            raise ConflictError(code=ErrorCode.COLLECTION_DUPLICATE_ENTRY)
        self._session().add(entry)
        return entry
