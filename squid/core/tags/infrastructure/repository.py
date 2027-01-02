"""PostgreSQL tag-definition repository."""

from collections.abc import Callable, Sequence
from typing import override

from sqlalchemy import Select, exists, func, or_, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload, with_expression
from whenever import Instant

from squid.core.builds.domain.community import CommunityTag, TagUse
from squid.core.builds.domain.models import BuildStatus
from squid.core.builds.domain.tags import normalize_tag_name
from squid.core.builds.history import BuildEditContext
from squid.core.builds.infrastructure.edit_scope import build_edit_scope
from squid.core.builds.models import Build
from squid.core.creators.infrastructure.names import history_actors
from squid.core.edits.domain import Revision
from squid.core.edits.revisions import flush_revision
from squid.core.errors import ConflictError, NotFoundError
from squid.core.pagination import Page, PageSelector
from squid.core.persistence.paging import KeysetOrder
from squid.core.tags.application import TagDefinitionRepository, TagProposal
from squid.core.tags.domain import TagAuthority, TagModerationStatus, TagSemanticKind
from squid.core.tags.infrastructure.community import lock_community_names, matching_tag
from squid.core.tags.infrastructure.loading import definition_display_options
from squid.core.tags.models import (
    TagAlias,
    TagApplicability,
    TagAssignment,
    TagDefinition,
    TagImplication,
    TagReviewAction,
    TagSlug,
    TagTranslation,
)


class PostgresTagDefinitionRepository(TagDefinitionRepository):
    """Persist definitions and assignments in the caller's transaction."""

    def __init__(self, active_session: Callable[[], AsyncSession]) -> None:
        self._active_session = active_session

    def record_review(self, review: TagReviewAction) -> None:
        self._active_session().add(review)

    async def begin_name_review(self, review: TagReviewAction, proposals: Sequence[int]) -> int:
        session = self._active_session()
        first, *others = (
            await session.scalars(
                select(TagReviewAction)
                .where(TagReviewAction.tag_id.in_(proposals), TagReviewAction.action.in_(("approved", "rejected")))
                .order_by(TagReviewAction.id)
                .with_for_update()
            )
        ).all() or (review,)
        for other in others:
            await session.delete(other)
        if first is review:
            session.add(review)
        else:
            first.action, first.target = review.action, review.target
        await session.flush()
        return first.id

    async def finish_name_review(self, review_id: int, mapped: Sequence[int], failed: Sequence[int]) -> None:
        review = await self._active_session().get_one(TagReviewAction, review_id, with_for_update=True)
        # A repeated approval finds only the builds the first one did not change.
        review.mapped = list(dict.fromkeys((*review.mapped, *mapped)))
        review.failed = list(failed)

    @staticmethod
    def _proposal_query(status: TagModerationStatus) -> Select[TagDefinition]:
        return select(TagDefinition).where(
            TagDefinition.moderation_status == status,
            TagDefinition.withdrawn.is_(False),
            TagDefinition.authority == TagAuthority.USER,
            TagDefinition.semantic_kind == TagSemanticKind.SHOWCASE,
        )

    @override
    async def proposal_definitions(self, status: TagModerationStatus) -> Sequence[TagDefinition]:
        query = self._proposal_query(status).order_by(TagDefinition.created_at, TagDefinition.id)
        return tuple(await self._active_session().scalars(query))

    @override
    async def proposals(self, status: TagModerationStatus) -> Sequence[TagProposal]:
        return await self._with_proposers(await self.proposal_definitions(status))

    @override
    async def proposal_page(
        self, status: TagModerationStatus, selector: PageSelector, page_size: int
    ) -> Page[TagProposal]:
        order = KeysetOrder("oldest", TagDefinition.created_at, TagDefinition.id, descending=False)
        page = await order.page(self._active_session(), self._proposal_query(status), selector, page_size=page_size)
        return page.with_items(await self._with_proposers(page.items))

    async def _with_proposers(self, definitions: Sequence[TagDefinition]) -> tuple[TagProposal, ...]:
        # Only moderators list proposals, so hidden profiles keep their names here.
        proposers = await history_actors(
            self._active_session(),
            {tag.created_by_account_id for tag in definitions if tag.created_by_account_id is not None},
            private=True,
        )
        return tuple(
            TagProposal(
                definition,
                None if definition.created_by_account_id is None else proposers.get(definition.created_by_account_id),
            )
            for definition in definitions
        )

    @staticmethod
    def _public_query(roots: Select[int]) -> Select[TagDefinition]:
        met = TagImplication.met_by(roots)
        builds = (
            select(met.c.root_id, func.count(TagAssignment.build_id.distinct()).label("total"))
            .join(TagAssignment, TagAssignment.tag_id == met.c.tag_id)
            .join(Build, (Build.id == TagAssignment.build_id) & (Build.category == met.c.build_kind))
            .where(Build.submission_status == BuildStatus.APPROVED)
            .group_by(met.c.root_id)
            .subquery()
        )
        public = (TagDefinition.moderation_status == TagModerationStatus.APPROVED) & ~TagDefinition.withdrawn
        # A broader tier can also be a root. Refreshing it during the relationship load
        # would discard data already loaded for that root.
        return (
            select(TagDefinition)
            .where(TagDefinition.id.in_(roots))
            .outerjoin(builds, builds.c.root_id == TagDefinition.id)
            .options(
                selectinload(TagDefinition.aliases),
                selectinload(TagDefinition.applicabilities),
                selectinload(TagDefinition.broader_tags.and_(public)),
                with_expression(TagDefinition.build_count, func.coalesce(builds.c.total, 0)),
                *definition_display_options(),
            )
        )

    @override
    async def get(self, tag_id: int | str) -> TagDefinition | None:
        public = (TagDefinition.moderation_status == TagModerationStatus.APPROVED) & ~TagDefinition.withdrawn
        roots = select(TagDefinition.id)
        if isinstance(tag_id, str):
            roots = roots.join(TagSlug, TagSlug.tag_id == TagDefinition.id).where(TagSlug.slug == tag_id)
        else:
            roots = roots.where(TagDefinition.id == tag_id)
        # A previous glossary lookup may have loaded this tag as a related tier without its counts.
        statement = (
            self._public_query(roots)
            .options(selectinload(TagDefinition.narrower_tags.and_(public)))
            .execution_options(populate_existing=True)
        )
        return await self._active_session().scalar(statement)

    @override
    async def reserve_identity(self) -> int:
        identity = await self._active_session().scalar(
            text("SELECT nextval(pg_get_serial_sequence('tag_definitions', 'id'))")
        )
        assert isinstance(identity, int)
        return identity

    async def proposal_for_update(self, tag_id: int) -> TagDefinition | None:
        await self._active_session().execute(
            select(func.pg_advisory_xact_lock(func.hashtextextended(f"tag:{tag_id}", 0)))
        )
        return await self.get_for_update(tag_id)

    async def create_reserved(self, definition: TagDefinition) -> None:
        self._active_session().add(definition)
        await self._active_session().flush()

    async def query_name_available(self, name: str, tag_id: int) -> bool:
        session = self._active_session()
        await session.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(f"tag-query:{name}", 0))))
        return (
            await session.scalar(
                select(TagDefinition.id).where(
                    TagDefinition.query_name == name,
                    TagDefinition.id != tag_id,
                    TagDefinition.moderation_status != TagModerationStatus.REJECTED,
                    ~TagDefinition.withdrawn,
                )
            )
            is None
        )

    async def is_unused(self, tag_id: int) -> bool:
        used = await self._active_session().scalar(
            select(
                or_(
                    exists().where(TagAssignment.tag_id == tag_id),
                    exists().where(TagAlias.tag_id == tag_id),
                    exists().where(TagApplicability.tag_id == tag_id),
                )
            )
        )
        return not used

    async def get_for_update(self, tag_id: int) -> TagDefinition | None:
        return await self._active_session().get(TagDefinition, tag_id, with_for_update=True)

    async def flush_definition_revision(self, definition: TagDefinition, expected: Revision) -> Revision:
        return await flush_revision(self._active_session(), definition, expected)

    @override
    async def approved(
        self,
        *,
        kind: TagSemanticKind | None = None,
        authority: TagAuthority | None = None,
        q: str = "",
        keys: set[str] | None = None,
    ) -> Sequence[TagDefinition]:
        session = self._active_session()
        roots = select(TagDefinition.id).where(
            TagDefinition.moderation_status == TagModerationStatus.APPROVED, TagDefinition.withdrawn.is_(False)
        )
        if keys is not None:
            roots = roots.where(TagDefinition.stable_key.in_(keys))
        if kind is not None:
            roots = roots.where(TagDefinition.semantic_kind == kind)
        if authority is not None:
            roots = roots.where(TagDefinition.authority == authority)
        prefix = " ".join(q.casefold().split())
        if prefix:
            roots = roots.where(
                or_(
                    TagDefinition.normalized_name.startswith(prefix, autoescape=True),
                    TagDefinition.aliases.any(TagAlias.normalized_alias.startswith(prefix, autoescape=True)),
                    TagDefinition.translations.any(
                        func.lower(TagTranslation.label).startswith(prefix, autoescape=True)
                    ),
                )
            )
        statement = self._public_query(roots).order_by(TagDefinition.normalized_name, TagDefinition.id)
        return (await session.scalars(statement)).all()

    @override
    async def set_status(self, tag_id: int, status: TagModerationStatus) -> TagDefinition | None:
        session = self._active_session()
        row = await session.get(TagDefinition, tag_id, with_for_update=True)
        if row is None:
            return None
        # Queue the public search refresh with the status change so neither can commit alone.
        row.moderation_status = status
        row.archived_at = Instant.now() if status is TagModerationStatus.ARCHIVED else None
        row.updated_at = Instant.now()
        await session.flush()
        await session.execute(
            text("SELECT upsert_search_projection_request('metadata', :source_key, :action)"),
            {
                "source_key": f"tag:{tag_id}",
                "action": "upsert" if status is TagModerationStatus.APPROVED else "delete",
            },
        )
        return row

    async def community_uses(self, tag_id: int) -> list[TagUse]:
        rows = await self._active_session().scalars(
            select(TagAssignment).where(TagAssignment.tag_id == tag_id).order_by(TagAssignment.build_id)
        )
        return [TagUse(row.build_id, row.definition_revision, row.inherited_from, str(row.created_at)) for row in rows]

    async def community_for_update(self, tag_id: int, revision: int) -> TagDefinition:
        session = self._active_session()
        await lock_community_names(session)
        tag = await session.scalar(
            select(TagDefinition)
            .where(TagDefinition.id == tag_id)
            .options(selectinload(TagDefinition.aliases))
            .with_for_update()
        )
        if tag is None or tag.withdrawn or not tag.is_community:
            raise NotFoundError
        if tag.revision != revision or tag.moderation_status not in {
            TagModerationStatus.APPROVED,
            TagModerationStatus.ARCHIVED,
        }:
            raise ConflictError
        return tag

    async def revise_community(self, tag: TagDefinition, change: CommunityTag) -> None:
        session = self._active_session()
        if tag.moderation_status != TagModerationStatus.APPROVED:
            raise ConflictError
        key = normalize_tag_name(change.name)
        if key != tag.normalized_name:
            match = await matching_tag(session, change.name)
            if match is not None and match.id != tag.id:
                raise ConflictError
            if tag.normalized_name not in {a.normalized_alias for a in tag.aliases}:
                tag.aliases.append(TagAlias(alias=tag.display_name, normalized_alias=tag.normalized_name))
        tag.previous_meanings = [
            *tag.previous_meanings,
            {
                "revision": tag.revision,
                "name": tag.display_name,
                "description": tag.description,
                "until": str(Instant.now()),
            },
        ]
        tag.normalized_name = key
        tag.display_name = change.name
        tag.description = change.description
        tag.updated_at = Instant.now()
        await session.flush()

    async def reassign_community(
        self, source: TagDefinition, actor: int, *, merge_into: int | None, choices: dict[int, list[int]]
    ) -> None:
        """Freeze the source. A split consumes only the rows the reviewer decided."""
        session = self._active_session()
        targets = {merge_into} if merge_into is not None else {key for keys in choices.values() for key in keys}
        destinations = {
            t.id: t
            for t in await session.scalars(
                select(TagDefinition)
                .where(TagDefinition.id.in_(targets))
                .options(selectinload(TagDefinition.aliases))
                .with_for_update()
            )
        }
        if (
            source.id in targets
            or targets != destinations.keys()
            or any(
                not t.is_community
                or t.withdrawn
                or t.moderation_status != TagModerationStatus.APPROVED
                or t.edition is not None
                for t in destinations.values()
            )
        ):
            raise ConflictError
        if merge_into is not None:
            if source.moderation_status != TagModerationStatus.APPROVED or choices:
                raise ConflictError
            destination = destinations[merge_into]
            known = {destination.normalized_name, *(a.normalized_alias for a in destination.aliases)}
            for name in [source.display_name, *source.alias_names]:
                key = normalize_tag_name(name)
                if key not in known:
                    destination.aliases.append(TagAlias(alias=name, normalized_alias=key))
                    known.add(key)
            destination.updated_at = Instant.now()
        archives = source.moderation_status == TagModerationStatus.APPROVED
        if archives:
            source.moderation_status = TagModerationStatus.ARCHIVED
            source.archived_at = source.updated_at = Instant.now()
        await session.flush()
        statement = select(TagAssignment).where(TagAssignment.tag_id == source.id)
        if merge_into is None:
            statement = statement.where(TagAssignment.build_id.in_(choices))
        async with build_edit_scope(
            session, BuildEditContext.from_actor(actor, source="community_tags", operation="moderation")
        ):
            rows = (await session.scalars(statement.order_by(TagAssignment.build_id).with_for_update())).all()
            if merge_into is None and len(rows) != len(choices):
                raise ConflictError
            for old in rows:
                for target in [merge_into] if merge_into is not None else set(choices[old.build_id]):
                    await session.execute(
                        pg_insert(TagAssignment)
                        .values(
                            build_id=old.build_id,
                            tag_id=target,
                            value_type="none",
                            origin="moderated",
                            definition_revision=destinations[target].revision,
                            inherited_from=source.id,
                            created_by_account_id=old.created_by_account_id,
                            created_at=old.created_at,
                        )
                        .on_conflict_do_nothing(index_elements=["build_id", "tag_id"])
                    )
                await session.delete(old)
        if archives or choices:
            self.record_review(
                TagReviewAction(
                    reviewer_id=actor,
                    kind=source.semantic_kind.value,
                    name=source.display_name,
                    action="merged" if merge_into is not None else "reassigned" if choices else "archived",
                    tag_id=source.id,
                    target=None if merge_into is None else destinations[merge_into].display_name,
                    mapped=[row.build_id for row in rows],
                )
            )
