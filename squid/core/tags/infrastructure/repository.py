"""PostgreSQL tag-definition repository."""

from collections.abc import Callable, Sequence
from typing import override

from sqlalchemy import Nullable, Select, exists, func, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload, with_expression
from whenever import Instant

from squid.core.accounts.models import Account, AccountProfile
from squid.core.builds.domain.models import BuildStatus
from squid.core.builds.history import HistoryActor
from squid.core.builds.models import Build
from squid.core.edits.domain import Revision
from squid.core.edits.revisions import flush_revision
from squid.core.records.timeline_models import RecordCategory, TimelineCurrent, TimelineOutcomeBuild
from squid.core.tags.application import TagDefinitionRepository, TagProposal
from squid.core.tags.domain import TagAuthority, TagModerationStatus, TagSemanticKind, TagValueType
from squid.core.tags.models import TagAlias, TagApplicability, TagAssignment, TagDefinition, TagRelation, TagSlug


class PostgresTagDefinitionRepository(TagDefinitionRepository):
    """Persist definitions and assignments in the caller's transaction."""

    def __init__(self, active_session: Callable[[], AsyncSession]) -> None:
        self._active_session = active_session

    @override
    async def create_showcase(
        self,
        *,
        stable_key: str,
        display_name: str,
        normalized_name: str,
        value_type: TagValueType,
        query_name: str | None,
        created_by_account_id: int,
    ) -> TagDefinition:
        row = TagDefinition(
            stable_key=stable_key,
            display_name=display_name,
            normalized_name=normalized_name,
            query_name=query_name,
            authority=TagAuthority.USER,
            semantic_kind=TagSemanticKind.SHOWCASE,
            restriction_type=None,
            value_type=value_type,
            record_operator=None,
            canonical_unit=None,
            default_display_unit=None,
            numeric_step=None,
            render_template="{name}" if value_type is TagValueType.NONE else "{name}: {value}{unit}",
            moderation_status=TagModerationStatus.PENDING,
            created_by_account_id=created_by_account_id,
            archived_at=None,
        )
        session = self._active_session()
        session.add(row)
        await session.flush()
        return row

    @override
    async def proposals(self, status: TagModerationStatus) -> Sequence[TagProposal]:
        session = self._active_session()
        rows = (
            await session.execute(
                select(TagDefinition, Nullable(Account.public_account_id), AccountProfile.display_name)
                .outerjoin(Account, Account.id == TagDefinition.created_by_account_id)
                .outerjoin(AccountProfile, (AccountProfile.account_id == Account.id) & AccountProfile.hidden.is_(False))
                .where(
                    TagDefinition.moderation_status == status,
                    TagDefinition.withdrawn.is_(False),
                    TagDefinition.authority == TagAuthority.USER,
                    TagDefinition.semantic_kind == TagSemanticKind.SHOWCASE,
                )
                .order_by(TagDefinition.created_at, TagDefinition.id)
            )
        ).all()
        return tuple(
            TagProposal(definition, None if public_id is None else HistoryActor(name, public_id))
            for definition, public_id, name in rows
        )

    @staticmethod
    def _public_query(roots: Select[int]) -> Select[TagDefinition]:
        subtypes = TagRelation.subtype_pairs(roots)
        builds = (
            select(subtypes.c.ancestor_id, func.count(TagAssignment.build_id.distinct()).label("total"))
            .join(TagAssignment, TagAssignment.tag_id == subtypes.c.tag_id)
            .join(Build, Build.id == TagAssignment.build_id)
            .where(Build.submission_status == BuildStatus.APPROVED)
            .group_by(subtypes.c.ancestor_id)
            .subquery()
        )
        # Patterns and restrictions describe the category. Showcase tags describe its current holders.
        categories = (
            select(
                TimelineCurrent.title_id,
                func.unnest(RecordCategory.type_ids + RecordCategory.restriction_ids).label("tag_id"),
            )
            .join(RecordCategory, RecordCategory.id == TimelineCurrent.category_id)
            .where(TimelineCurrent.releases.is_(None))
        )
        showcases = (
            select(TimelineCurrent.title_id, TagAssignment.tag_id)
            .join(TimelineOutcomeBuild, TimelineOutcomeBuild.outcome_id == TimelineCurrent.outcome_id)
            .join(Build, Build.id == TimelineOutcomeBuild.build_id)
            .join(TagAssignment, TagAssignment.build_id == Build.id)
            .join(TagDefinition, TagDefinition.id == TagAssignment.tag_id)
            .where(
                TimelineCurrent.releases.is_(None),
                ~TimelineOutcomeBuild.tied,
                Build.submission_status == BuildStatus.APPROVED,
                TagDefinition.semantic_kind == TagSemanticKind.SHOWCASE,
            )
        )
        memberships = categories.union_all(showcases).subquery()
        records = (
            select(subtypes.c.ancestor_id, func.count(memberships.c.title_id.distinct()).label("total"))
            .join(memberships, memberships.c.tag_id == subtypes.c.tag_id)
            .group_by(subtypes.c.ancestor_id)
            .subquery()
        )
        public = (TagDefinition.moderation_status == TagModerationStatus.APPROVED) & ~TagDefinition.withdrawn
        # A broader tier can also be a root. Refreshing it during the relationship load
        # would discard data already loaded for that root.
        return (
            select(TagDefinition)
            .where(TagDefinition.id.in_(roots))
            .outerjoin(builds, builds.c.ancestor_id == TagDefinition.id)
            .outerjoin(records, records.c.ancestor_id == TagDefinition.id)
            .options(
                selectinload(TagDefinition.aliases),
                selectinload(TagDefinition.applicabilities),
                selectinload(TagDefinition.broader_tags.and_(public)),
                with_expression(TagDefinition.build_count, func.coalesce(builds.c.total, 0)),
                with_expression(TagDefinition.record_count, func.coalesce(records.c.total, 0)),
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
                select(TagDefinition.id).where(TagDefinition.query_name == name, TagDefinition.id != tag_id)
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
        self, *, kind: TagSemanticKind | None = None, authority: TagAuthority | None = None, q: str = ""
    ) -> Sequence[TagDefinition]:
        session = self._active_session()
        roots = select(TagDefinition.id).where(
            TagDefinition.moderation_status == TagModerationStatus.APPROVED, TagDefinition.withdrawn.is_(False)
        )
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
