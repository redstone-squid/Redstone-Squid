"""Ordered collections of public catalogue items."""

import re
import unicodedata
from collections import defaultdict
from collections.abc import Callable, Sequence
from dataclasses import replace
from uuid import UUID

from sqlalchemy import ColumnElement, and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from squid.core.accounts.models import Account, AccountIdentity
from squid.core.builds.application.queries import BuildQueries, PublicBuildSummary
from squid.core.builds.domain.models import BuildStatus
from squid.core.builds.models import Build
from squid.core.collections.models import Collection, CollectionEntry, CollectionVisibility
from squid.core.collections.service import (
    CatalogueTarget,
    CollectionDetail,
    CollectionItem,
    CollectionPerson,
    CollectionRecord,
    CollectionSummary,
    CollectionTag,
    CollectionTarget,
    CreatorTarget,
)
from squid.core.creators.domain.profiles import avatar_url_for
from squid.core.creators.infrastructure.attribution import creator_public_ids
from squid.core.creators.infrastructure.names import account_names
from squid.core.creators.models import Creator
from squid.core.errors import ConflictError, ErrorCode, NotFoundError
from squid.core.i18n import tr
from squid.core.pagination import Page, PageSelector
from squid.core.persistence.paging import KeysetOrder
from squid.core.records.application.metrics import MetricUnit
from squid.core.records.application.results import RecordResult
from squid.core.records.domain import RecordCriterion
from squid.core.records.infrastructure.reads import (
    RecordTitle,
    TimelineCurrent,
    TimelineOutcome,
    record_holders,
    titled_records,
)
from squid.core.tags.domain.models import TagModerationStatus
from squid.core.tags.models import TagDefinition


async def public_people(
    session: AsyncSession, condition: ColumnElement[bool]
) -> list[tuple[Creator, CollectionPerson]]:
    """The visible creators matching `condition`, each with their card."""
    rows = (
        await session.execute(
            select(Creator, AccountIdentity)
            .outerjoin(
                AccountIdentity,
                and_(
                    AccountIdentity.id == Creator.avatar_identity_id,
                    AccountIdentity.account_id == Creator.account_id,
                    AccountIdentity.is_public,
                ),
            )
            .where(condition, ~Creator.hidden)
        )
    ).all()
    names = await account_names(session, {creator.account_id for creator, _ in rows if creator.account_id is not None})
    return [
        (
            creator,
            CollectionPerson(
                creator.public_id,
                names.get(creator.account_id) if creator.account_id is not None else creator.display_name,
                avatar_url_for(identity) if identity else None,
            ),
        )
        for creator, identity in rows
    ]


class PostgresCollectionRepository:
    def __init__(self, active_session: Callable[[], AsyncSession], build_queries: BuildQueries):
        self._active_session = active_session
        self._build_queries = build_queries

    async def lock_owner_and_count(self, owner: int) -> int:
        session = self._active_session()
        account = select(Account.id).where(Account.id == owner, Account.deleted_at.is_(None)).with_for_update()
        if await session.scalar(account) is None:
            raise NotFoundError
        return (
            await session.execute(
                select(func.count()).select_from(Collection).where(Collection.owner_account_id == owner)
            )
        ).scalar_one()

    def add(self, collection: Collection) -> None:
        self._active_session().add(collection)

    async def delete(self, row: Collection) -> None:
        await self._active_session().delete(row)

    async def remove_entry(self, collection: Collection, entry: CollectionEntry) -> None:
        # Cascades and explicit removals share a trigger that advances the parent revision.
        session = self._active_session()
        await session.delete(entry)
        await session.flush()
        await session.refresh(collection, ["revision", "updated_at"])

    async def list_page(
        self,
        owner: int | UUID,
        viewer: int | None,
        selector: PageSelector,
        page_size: int,
        target: CollectionTarget | None,
    ) -> Page[CollectionSummary]:
        statement = select(Collection)
        if isinstance(owner, UUID):
            ids = creator_public_ids()
            statement = (
                statement.join(Creator, Creator.account_id == Collection.owner_account_id)
                .join(ids, ids.c.creator_id == Creator.id)
                .where(
                    ids.c.public_id == owner,
                    ~Creator.hidden,
                    Collection.visibility == CollectionVisibility.PUBLIC,
                )
            )
        else:
            statement = statement.where(Collection.owner_account_id == owner)
        order = KeysetOrder("newest", Collection.updated_at, Collection.id, descending=True)
        page = await order.page(self._active_session(), statement, selector, page_size=page_size)
        summaries = await self._summaries(page.items, viewer, target)
        return page.with_items(summaries)

    async def _summaries(
        self, rows: Sequence[Collection], viewer: int | None, target: CollectionTarget | None
    ) -> list[CollectionSummary]:
        """Only hydrate the first four visible builds in each header."""
        if not rows:
            return []
        session = self._active_session()
        owner_ids = {row.owner_account_id for row in rows}
        people = {
            creator.account_id: person
            for creator, person in await public_people(session, Creator.account_id.in_(owner_ids))
        }
        e = CollectionEntry
        available_build = (
            select(Build.id).where(Build.id == e.build_id, Build.submission_status == BuildStatus.APPROVED).exists()
        )
        available_tag = (
            select(TagDefinition.id)
            .where(
                TagDefinition.id == e.tag_id,
                ~TagDefinition.withdrawn,
                TagDefinition.moderation_status == TagModerationStatus.APPROVED,
            )
            .exists()
        )
        available_record = select(RecordTitle.id).where(RecordTitle.record_id == e.record_id).exists()
        available_creator = select(Creator.id).where(Creator.id == e.creator_id, ~Creator.hidden).exists()
        visible = or_(available_build, available_tag, available_record, available_creator)
        ids = [row.id for row in rows]
        owned = [row.id for row in rows if row.owner_account_id == viewer]
        counts = dict(
            (
                await session.execute(
                    select(e.collection_id, func.count())
                    .where(e.collection_id.in_(ids), or_(e.collection_id.in_(owned), visible))
                    .group_by(e.collection_id)
                )
            ).all()
        )
        matches: dict[UUID, UUID] = {}
        if target is not None:
            predicate = getattr(e, f"{target.kind}_id") == target.id
            if isinstance(target, CreatorTarget):
                public_ids = creator_public_ids()
                predicate = e.creator_id.in_(select(public_ids.c.creator_id).where(public_ids.c.public_id == target.id))
            for collection_id, entry_id in await session.execute(
                select(e.collection_id, e.id).where(e.collection_id.in_(ids), predicate).order_by(e.position)
            ):
                matches.setdefault(collection_id, entry_id)
        ranked = (
            select(
                e.collection_id,
                e.build_id,
                func.row_number().over(partition_by=e.collection_id, order_by=e.position).label("ordinal"),
            )
            .where(e.collection_id.in_(ids), available_build)
            .subquery()
        )
        first = (
            await session.execute(
                select(ranked.c.collection_id, ranked.c.build_id)
                .where(ranked.c.ordinal <= 4)
                .order_by(ranked.c.ordinal)
            )
        ).all()
        previews = {
            b.build_id: b.preview
            for b in await self._build_queries.get_public_mentions(tuple({key for _, key in first}))
        }
        thumbnails = defaultdict(list)
        for collection_id, build_id in first:
            if preview := previews.get(build_id):
                thumbnails[collection_id].append(preview)
        return [
            CollectionSummary(
                row.id,
                row.title,
                row.visibility,
                row.revision,
                people.get(row.owner_account_id),
                row.description,
                row.updated_at.to_stdlib(),
                counts.get(row.id, 0),
                tuple(thumbnails[row.id]),
                matches.get(row.id),
            )
            for row in rows
        ]

    async def detail(self, row: Collection, *, owned: bool) -> CollectionDetail:
        session = self._active_session()
        await session.flush()
        entries = await self.entries(row.id)
        items = tuple(item for item in await self.resolve(entries) if owned or item.target is not None)
        builds = [item.card for item in items if isinstance(item.card, PublicBuildSummary)]
        owner = await public_people(session, Creator.account_id == row.owner_account_id)
        return CollectionDetail(
            row.id,
            row.title,
            row.visibility,
            row.revision,
            owner[0][1] if owner else None,
            row.description,
            row.updated_at.to_stdlib(),
            len(items),
            tuple(b.preview for b in builds[:4] if b.preview),
            None,
            items,
            owned,
        )

    async def get(self, collection_id: UUID, *, editing: bool) -> Collection | None:
        return await self._active_session().get(Collection, collection_id, with_for_update={"read": not editing})

    async def entries(self, collection_id: UUID) -> list[CollectionEntry]:
        return list(
            await self._active_session().scalars(
                select(CollectionEntry)
                .where(CollectionEntry.collection_id == collection_id)
                .order_by(CollectionEntry.position)
            )
        )

    async def resolve(self, entries: Sequence[CollectionEntry]) -> tuple[CollectionItem, ...]:
        build_ids = {row.build_id for row in entries if row.build_id is not None}
        session = self._active_session()
        builds = self._build_queries
        holders = set(await session.scalars(record_holders(build_ids))) if build_ids else set()
        summaries = {
            build.id: replace(build, holds_record=build.id in holders)
            for build in await builds.get_public_summaries(tuple(build_ids))
        }
        record_ids = {row.record_id for row in entries if row.record_id is not None}
        records = await titled_records(session, record_ids)
        record_cards = {}
        if records:
            results = {
                key: RecordResult.from_payload(payload)
                for key, payload in await session.execute(
                    select(TimelineCurrent.record_id, TimelineOutcome.payload)
                    .join(TimelineOutcome, TimelineOutcome.id == TimelineCurrent.outcome_id)
                    .where(TimelineCurrent.record_id.in_(records.keys()), TimelineCurrent.releases.is_(None))
                )
            }
            holder_ids = {id_ for result in results.values() for id_ in result.ranking.holder_ids}
            mentions = {b.build_id: b for b in await builds.get_public_mentions(tuple(holder_ids))}
            for key, (record, title) in records.items():
                name = title.name_for_category(record.category.identity, record.criterion)
                slug = re.sub(
                    r"[^a-z0-9]+",
                    "-",
                    "".join(
                        c for c in unicodedata.normalize("NFKD", name.inline) if not unicodedata.combining(c)
                    ).lower(),
                ).strip("-")
                criterion = RecordCriterion(record.criterion)
                result = results.get(key, RecordResult())
                holders = [id_ for id_ in result.ranking.holder_ids if id_ in mentions]
                metrics = result.metrics(record.build_kind, holders[0]) if holders else {}
                match criterion:
                    case RecordCriterion.FRONTIER:
                        deciding = None
                    case RecordCriterion.FIRST:
                        deciding = metrics.get("completion_at")
                    case RecordCriterion.SMALLEST | RecordCriterion.FASTEST_SMALLEST:
                        deciding = metrics.get("volume")
                    case RecordCriterion.FASTEST | RecordCriterion.SMALLEST_FASTEST:
                        deciding = next(
                            (
                                m
                                for m in metrics.values()
                                if m.unit in (MetricUnit.GAME_TICKS, MetricUnit.BLOCKS_PER_SECOND)
                            ),
                            None,
                        )
                record_cards[key] = CollectionRecord(
                    name,
                    record.category.identity.edition,
                    slug,
                    criterion,
                    deciding,
                    tuple(mentions[id_] for id_ in holders),
                )
        tag_ids = {row.tag_id for row in entries if row.tag_id is not None}
        tags = (
            {
                tag.id: CollectionTag(tag.label, tag.slug, tag.semantic_kind, tag.explanation)
                for tag in await session.scalars(
                    select(TagDefinition).where(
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
        people = {creator.id: person for creator, person in await public_people(session, Creator.id.in_(creator_ids))}
        items = []
        for row in entries:
            target: CollectionTarget | None = None
            card: PublicBuildSummary | CollectionRecord | CollectionTag | CollectionPerson | None = None
            if row.build_id is not None and row.build_id in summaries:
                target = CatalogueTarget(kind="build", id=row.build_id)
                card = summaries[row.build_id]
            elif row.record_id is not None and row.record_id in record_cards:
                target = CatalogueTarget(kind="record", id=row.record_id)
                card = record_cards[row.record_id]
            elif row.tag_id is not None and row.tag_id in tags:
                target = CatalogueTarget(kind="tag", id=row.tag_id)
                card = tags[row.tag_id]
            elif row.creator_id is not None and row.creator_id in people:
                card = people[row.creator_id]
                target = CreatorTarget(kind="creator", id=card.id)
            items.append(CollectionItem(row.id, row.note, target, card))
        return tuple(items)

    async def append(
        self, collection_id: UUID, position: int, target: CollectionTarget, note: str | None
    ) -> CollectionEntry:
        entry = CollectionEntry(collection_id=collection_id, position=position, note=note)
        match target:
            case CreatorTarget():
                ids = creator_public_ids()
                entry.creator_id = await self._active_session().scalar(
                    select(ids.c.creator_id).where(ids.c.public_id == target.id)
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
        if await self._active_session().scalar(duplicate) is not None:
            raise ConflictError(
                tr(t"collection-duplicate-entry = This item is already in the collection."),
                code=ErrorCode.COLLECTION_DUPLICATE_ENTRY,
            )
        self._active_session().add(entry)
        return entry
