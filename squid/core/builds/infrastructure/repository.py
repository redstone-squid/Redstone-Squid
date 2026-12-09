"""Load and persist builds, their relationships, and source-message details."""

import logging
import uuid
from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import replace
from decimal import Decimal
from typing import Any, cast

from sqlalchemy import (
    Select,
    String,
    Table,
    case,
    delete,
    false,
    func,
    literal,
    select,
    text,
    true,
    update,
)
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import raiseload, selectinload
from sqlalchemy.orm.attributes import flag_modified, set_committed_value
from sqlalchemy.orm.exc import StaleDataError
from whenever import Instant

from squid.core.accounts.domain import fold_creator_name
from squid.core.accounts.infrastructure.attribution import attributed_credits, public_account_ids
from squid.core.accounts.models import Account, AccountProfile, CreatorAlias
from squid.core.builds.application.queries import (
    COLLABORATORS_SHOWN,
    BuildAccess,
    BuildListSort,
    BuildTagChoice,
    BuildTagChoices,
    CreatorBuilds,
    CreatorCollaborator,
    CreatorYear,
    ListedBuild,
    PublicBuildMention,
    PublicBuildPreview,
    PublicBuildSummary,
    PublicBuildTag,
)
from squid.core.builds.application.tags import validate_tag_editions
from squid.core.builds.domain import (
    ANY_DOOR_OPENING,
    EMPTY_BUILD_FILTERS,
    FLIPPABLE_ORIENTATIONS,
    BuildCategory,
    BuildListFilters,
    BuildStatus,
    Credit,
    CreditRole,
    Info,
    OpeningChoice,
    RestrictionTypeLiteral,
    UnresolvedTags,
)
from squid.core.builds.domain.compatibility import BuildEditions, PendingVersionResults, VersionResultStatus
from squid.core.builds.domain.events import BuildEdited
from squid.core.builds.errors import BuildNotFoundError, BuildRevisionMismatchError, InvalidBuildError
from squid.core.builds.history import BuildEditActor, BuildEditContext, HistoryOperation
from squid.core.builds.infrastructure.edit_scope import build_edit_scope
from squid.core.builds.infrastructure.listing import count_opening_choices, filter_build_listing
from squid.core.builds.infrastructure.loading import BuildLoader
from squid.core.builds.models import (
    BUILD_CLASS_BY_CATEGORY,
    Build,
    BuildCompatibleVersion,
    BuildCredit,
    BuildLink,
    BuildSourceMessage,
    BuildVersion,
    BuildVersionReport,
    Door,
    Entrance,
    Extender,
)
from squid.core.errors import DataIntegrityError, InvalidStateError, PersistenceError
from squid.core.events.infrastructure.repository import publish_domain_event
from squid.core.messages.domain import MessageSnapshot, snowflake_timestamp_ms
from squid.core.messages.models import Message
from squid.core.pagination import FIRST_PAGE, Page, PageSelector
from squid.core.persistence.paging import KeysetOrder
from squid.core.search.models import SearchDocument
from squid.core.settings.infrastructure.repository import ensure_server_settings
from squid.core.submissions.domain.build_edit import DraftFileEdit
from squid.core.submissions.infrastructure.edit_files import BuildFileEditor
from squid.core.submissions.models.reviews import BuildSubmission
from squid.core.tags.domain import TagSemanticKind, TagValueType
from squid.core.tags.infrastructure.loading import assignment_display_options, definition_display_options
from squid.core.tags.models import (
    TagAssignment,
    TagDefinition,
    TagRelation,
    TagSlug,
    UnitDefinition,
)
from squid.core.versions.domain import ReleaseCatalogue
from squid.core.versions.infrastructure.catalogue import ReleaseSnapshot
from squid.core.versions.models import Version
from squid.core.voting.models import VoteSession

logger = logging.getLogger(__name__)


def _mapper_load_options() -> tuple[Any, ...]:
    """Load tags and links needed to populate a build.

    BuildLoader batches creator and version lookups itself. raiseload prevents
    accidental per-build queries through those relationships.
    """
    return (
        selectinload(Build.tags).options(*assignment_display_options()),
        selectinload(Build.links),
        raiseload(Build.build_credits),
        raiseload(Build.build_versions),
    )


def _write_load_options() -> tuple[Any, ...]:
    """Load every relationship that _setup_relationships replaces during an update."""
    return (
        selectinload(Build.tags).options(*assignment_display_options()),
        selectinload(Build.links),
        selectinload(Build.build_credits),
        selectinload(Build.build_versions),
    )


def _public_summary_from_selected_row(
    row: Mapping[str, Any],
    *,
    retained_preview: PublicBuildPreview | None = None,
    credits: Sequence[Credit],
    versions: Sequence[str],
    catalogue: ReleaseCatalogue,
    links: Sequence[BuildLink],
    tags: Sequence[PublicBuildTag],
    title_tags: Mapping[str, Sequence[str]],
    assignments: Sequence[TagAssignment],
) -> PublicBuildSummary:
    """Map only the columns selected by the public-summary read model."""
    try:
        category = BuildCategory(row["category"])
        status = BuildStatus(row["submission_status"])
    except (TypeError, ValueError) as exc:
        msg = "A public build has invalid category or status metadata."
        raise DataIntegrityError(msg, context={"build_id": row.get("id")}) from exc

    # The listing selects only the unresolved tag keys from extra_info; titles need nothing else.
    stored = {key: row[key] for key in ("unknown_restrictions", "unknown_patterns") if row[key] is not None}
    try:
        unresolved = UnresolvedTags.read(cast(Info, stored))
    except DataIntegrityError as exc:
        msg = "A public build has malformed unresolved tags."
        raise DataIntegrityError(msg, context={"build_id": row["id"]}) from exc
    extra_info: Info = {}
    unresolved.write(extra_info)

    common: dict[str, Any] = {
        "id": row["id"],
        "revision": row["revision"],
        "submission_status": status,
        "versions": list(versions),
        "version_spec": row["version_spec"],
        "width": row["width"],
        "height": row["height"],
        "depth": row["depth"],
        "dimensions_approximate": row["dimensions_approximate"],
        "reported_volume_approximate": row["reported_volume_approximate"],
        "reported_volume": row["reported_volume"],
        "tags": list(assignments),
        "patterns": list(title_tags["patterns"]),
        "wiring_placement_restrictions": list(title_tags["wiring-placement"]),
        "animated_restrictions": list(title_tags["animated"]),
        "component_restrictions": list(title_tags["component"]),
        "miscellaneous_restrictions": list(title_tags["miscellaneous"]),
        "extra_info": extra_info,
        "credits": list(credits),
        "links": list(links),
        "display_name": row["display_name"],
        "submission_time": row["submission_time"],
        "edited_time": row["edited_time"],
        "ai_generated": row["ai_generated"],
    }
    if category in (BuildCategory.DOOR, BuildCategory.ENTRANCE):
        common.update(
            door_width=row["door_width"],
            door_height=row["door_height"],
            door_depth=row["door_depth"],
            normal_opening_time=row["normal_opening_time"],
            normal_closing_time=row["normal_closing_time"],
            normal_closing_time_approximate=row["normal_closing_time_approximate"],
            normal_opening_time_approximate=row["normal_opening_time_approximate"],
        )
    if category is BuildCategory.DOOR:
        build = Door(**common, orientation=row["door_orientation"], parameterization=row["door_expansion"])
    elif category is BuildCategory.EXTENDER:
        build = Extender(
            **common,
            orientation=row["extender_orientation"],
            extension_length=row["extension_length"],
            extender_type=row["extender_type"],
        )
    else:
        build = BUILD_CLASS_BY_CATEGORY[category](**common)
    build.retained_preview = retained_preview
    build.release_catalogue = catalogue
    try:
        return replace(PublicBuildSummary.from_build(build), tags=tuple(tags))
    except InvalidBuildError as exc:
        msg = "A public build cannot be rendered from its persisted category metadata."
        raise DataIntegrityError(msg, context={"build_id": row["id"]}) from exc


class PostgresBuildRepository:
    """Load and save build entities within the caller's transaction."""

    __slots__ = ("_active_session", "_loader")

    def __init__(self, active_session: Callable[[], AsyncSession], *, media_base_url: str | None = None) -> None:
        self._active_session = active_session
        self._loader = BuildLoader(media_base_url)

    async def apply_files(self, build: Build, files: DraftFileEdit, author_account_id: int) -> None:
        await BuildFileEditor(self._active_session).apply(build, files, author_account_id)

    async def get(self, build_id: int) -> Build | None:
        """Load a build and its related display facts, or return None if missing."""
        session = self._active_session()
        statement = select(Build).where(Build.id == build_id).options(*_mapper_load_options())
        result = await session.execute(statement)
        build = result.unique().scalar_one_or_none()
        if build is None:
            return None
        return await self._loader.load(session, build)

    async def get_for_update(self, build_id: int) -> Build | None:
        """Load a build and hold its row lock until the caller's transaction ends."""
        session = self._active_session()
        await session.execute(
            select(func.pg_advisory_xact_lock_shared(func.hashtextextended("build compatibility", 0)))
        )
        row = await session.scalar(
            select(Build).where(Build.id == build_id).options(*_mapper_load_options()).with_for_update(of=Build.id)
        )
        return None if row is None else await self._loader.load(session, row)

    async def get_many(self, build_ids: Sequence[int]) -> list[Build]:
        """Load builds in requested order, repeating duplicate IDs and omitting missing rows."""
        if not build_ids:
            return []
        session = self._active_session()
        rows = (
            (await session.scalars(select(Build).where(Build.id.in_(build_ids)).options(*_mapper_load_options())))
            .unique()
            .all()
        )
        by_id = {build.id: build for build in await self._loader.load_many(session, rows)}
        return [by_id[build_id] for build_id in build_ids if build_id in by_id]

    async def get_summaries(self, build_ids: Sequence[int]) -> Sequence[ListedBuild]:
        """Summarize builds of any status in requested order, repeating duplicate IDs and omitting missing rows."""
        by_id = await self._summaries(build_ids, approved_only=False)
        return tuple(by_id[build_id] for build_id in build_ids if build_id in by_id)

    async def get_public_summaries(self, build_ids: Sequence[int]) -> Sequence[PublicBuildSummary]:
        """Return selected public fields for approved builds in requested order.

        Unlike `get_many`, this never loads facts that only the aggregate needs, such as submitter
        identities, source messages, moderation notes, embeddings, or attachment evidence.
        """
        by_id = await self._summaries(build_ids, approved_only=True)
        return tuple(by_id[build_id].summary for build_id in build_ids if build_id in by_id)

    async def approved_successors(self, build_id: int) -> Sequence[int]:
        return (
            await self._active_session().scalars(
                select(Build.id)
                .where(Build.predecessor_id == build_id, Build.submission_status == BuildStatus.APPROVED)
                .order_by(Build.id)
            )
        ).all()

    async def get_public_links(self, build_id: int) -> Sequence[BuildLink]:
        builds = Build.__table__
        return (
            await self._active_session().scalars(
                select(BuildLink)
                .join(builds, builds.c.id == BuildLink.build_id)
                .where(BuildLink.build_id == build_id, builds.c.submission_status == BuildStatus.APPROVED)
            )
        ).all()

    async def get_public_mentions(self, build_ids: Sequence[int]) -> Sequence[PublicBuildMention]:
        by_id = await self._summaries(build_ids, approved_only=True)
        return tuple(PublicBuildMention.from_summary(by_id[id].summary) for id in build_ids if id in by_id)

    async def _summaries(self, build_ids: Sequence[int], *, approved_only: bool) -> dict[int, ListedBuild]:
        if not build_ids:
            return {}
        # Core tables keep the joins explicit: subtype ORM columns resolve to their own table, so an ORM
        # projection would still have to name each table to outer-join it rather than cross-join it.
        builds = Build.__table__
        entrance = Entrance.__table__
        door = Door.__table__
        extender = Extender.__table__
        session = self._active_session()
        rows = (
            (
                await session.execute(
                    select(
                        builds.c.id.label("id"),
                        builds.c.revision.label("revision"),
                        builds.c.submission_status.label("submission_status"),
                        builds.c.submitter_account_id.label("submitter_account_id"),
                        builds.c.category.label("category"),
                        builds.c.width.label("width"),
                        builds.c.height.label("height"),
                        builds.c.depth.label("depth"),
                        builds.c.dimensions_approximate.label("dimensions_approximate"),
                        builds.c.reported_volume_approximate.label("reported_volume_approximate"),
                        builds.c.reported_volume.label("reported_volume"),
                        builds.c.display_name.label("display_name"),
                        builds.c.version_spec.label("version_spec"),
                        builds.c.submission_time.label("submission_time"),
                        builds.c.edited_time.label("edited_time"),
                        builds.c.ai_generated.label("ai_generated"),
                        builds.c.extra_info["unknown_restrictions"].label("unknown_restrictions"),
                        builds.c.extra_info["unknown_patterns"].label("unknown_patterns"),
                        door.c.orientation.label("door_orientation"),
                        door.c.parameterization.label("door_expansion"),
                        entrance.c.door_width.label("door_width"),
                        entrance.c.door_height.label("door_height"),
                        entrance.c.door_depth.label("door_depth"),
                        entrance.c.normal_opening_time.label("normal_opening_time"),
                        entrance.c.normal_closing_time.label("normal_closing_time"),
                        entrance.c.normal_closing_time_approximate.label("normal_closing_time_approximate"),
                        entrance.c.normal_opening_time_approximate.label("normal_opening_time_approximate"),
                        extender.c.orientation.label("extender_orientation"),
                        extender.c.extension_length.label("extension_length"),
                        extender.c.extender_type.label("extender_type"),
                    )
                    .select_from(builds)
                    .outerjoin(entrance, entrance.c.build_id == builds.c.id)
                    .outerjoin(door, door.c.build_id == builds.c.id)
                    .outerjoin(extender, extender.c.build_id == builds.c.id)
                    .where(
                        builds.c.id.in_(build_ids),
                        builds.c.submission_status == BuildStatus.APPROVED if approved_only else true(),
                    )
                )
            )
            .mappings()
            .all()
        )
        found_ids = tuple(row["id"] for row in rows)
        if not found_ids:
            return {}

        credits: dict[int, list[Credit]] = defaultdict(list)
        creator_accounts: dict[int, set[int]] = defaultdict(set)
        for credit, linked_account, public_account_id in await session.execute(BuildLoader.credit_rows(found_ids)):
            credits[credit.build_id].append(credit.to_credit(public_account_id))
            if credit.role is CreditRole.CREATOR and linked_account is not None:
                creator_accounts[credit.build_id].add(linked_account)

        versions: dict[int, list[str]] = defaultdict(list)
        for build_id, edition, label in await session.execute(
            select(
                BuildCompatibleVersion.build_id,
                Version.edition,
                Version.label,
            )
            .join(Version, Version.id == BuildCompatibleVersion.version_id)
            .where(BuildCompatibleVersion.build_id.in_(found_ids))
            # BuildLoader's order, so summaries match those copied from whole builds.
            .order_by(
                BuildCompatibleVersion.build_id,
                Version.edition,
                Version.sort_order,
            )
        ):
            versions[build_id].append(f"{edition} {label}")

        links: dict[int, list[BuildLink]] = defaultdict(list)
        for build_id, url, media_type, mirrored_url, thumbnail_url, medium_url in await session.execute(
            select(
                BuildLink.build_id,
                BuildLink.url,
                BuildLink.media_type,
                BuildLink.mirrored_url,
                BuildLink.thumbnail_url,
                BuildLink.medium_url,
            )
            .where(
                BuildLink.build_id.in_(found_ids),
                BuildLink.media_type.in_(("render", "image")),
            )
            .order_by(BuildLink.build_id, BuildLink.url)
        ):
            if media_type in {"render", "image"}:
                link = BuildLink(url=url, media_type=media_type)
                link.mirrored_url = mirrored_url
                link.thumbnail_url = thumbnail_url
                link.medium_url = medium_url
                links[build_id].append(link)

        assignments: dict[int, list[TagAssignment]] = defaultdict(list)
        public_tags: dict[int, list[PublicBuildTag]] = defaultdict(list)
        title_tags: dict[int, dict[str, list[str]]] = defaultdict(
            lambda: {
                "patterns": [],
                "wiring-placement": [],
                "animated": [],
                "component": [],
                "miscellaneous": [],
            }
        )
        tag_rows = await session.execute(
            select(TagAssignment)
            .options(*assignment_display_options())
            .join(TagDefinition, TagDefinition.id == TagAssignment.tag_id)
            .where(TagAssignment.build_id.in_(found_ids))
            .order_by(
                TagAssignment.build_id,
                TagAssignment.display_order.nulls_last(),
                TagDefinition.normalized_name,
                TagAssignment.tag_id,
            )
        )
        for assignment in tag_rows.scalars():
            assignments[assignment.build_id].append(assignment)
            tag_row = assignment.definition
            value = assignment.presentation_value
            public_tags[assignment.build_id].append(
                PublicBuildTag(
                    key=tag_row.stable_key,
                    edition=tag_row.edition,
                    name=tag_row.display_name,
                    value=value,
                    unit=assignment.presentation_unit.key if assignment.presentation_unit else None,
                )
            )
            if tag_row.semantic_kind == TagSemanticKind.PATTERN:
                title_tags[assignment.build_id]["patterns"].append(tag_row.display_name)
            elif tag_row.semantic_kind == TagSemanticKind.RESTRICTION and tag_row.restriction_type is not None:
                title_tags[assignment.build_id][tag_row.restriction_type].append(tag_row.display_name)

        # Only approved builds show retained previews.
        approved = [row["id"] for row in rows if row["submission_status"] == BuildStatus.APPROVED]
        previews = await self._loader.retained_previews(session, approved)
        catalogue = (await ReleaseSnapshot.load(session)).catalogue
        return {
            row["id"]: ListedBuild(
                _public_summary_from_selected_row(
                    cast(Mapping[str, Any], row),
                    retained_preview=previews.get(row["id"]),
                    credits=credits[row["id"]],
                    versions=versions[row["id"]],
                    catalogue=catalogue,
                    links=links[row["id"]],
                    tags=public_tags[row["id"]],
                    title_tags=title_tags[row["id"]],
                    assignments=assignments[row["id"]],
                ),
                BuildStatus(row["submission_status"]),
                row["submitter_account_id"],
                frozenset(creator_accounts[row["id"]] | {row["submitter_account_id"]}),
            )
            for row in rows
        }

    async def get_by_source_submission_draft_id(self, draft_id: uuid.UUID) -> Build | None:
        """Load the build already created from a synchronized submission draft."""
        session = self._active_session()
        return await self._source(session, draft_id)

    async def _source(self, session: AsyncSession, draft_id: uuid.UUID) -> Build | None:
        """Read a source-draft build within a submission transaction."""
        sql_build = await session.scalar(
            select(Build).where(Build.source_submission_draft_id == draft_id).options(*_mapper_load_options())
        )
        if sql_build is None:
            return None
        return await self._loader.load(session, sql_build)

    async def list_page(
        self,
        *,
        statuses: frozenset[BuildStatus],
        filters: BuildListFilters = EMPTY_BUILD_FILTERS,
        submitter_account_id: int | None = None,
        sort: BuildListSort = BuildListSort.ID,
        selector: PageSelector = FIRST_PAGE,
        page_size: int,
    ) -> Page[Build]:
        """Load a page in display order, filtered by status and optional submitter.

        Ties in the sort value fall back to the ID and unknown values sort last, so every sort is total.
        """
        session = self._active_session()
        listing = filter_build_listing(
            select(Build), statuses=statuses, submitter_account_id=submitter_account_id, filters=filters
        )
        page = await _build_order(sort).page(
            session,
            listing.options(*_mapper_load_options()),
            selector,
            page_size=page_size,
            total=await self.count(statuses=statuses, filters=filters, submitter_account_id=submitter_account_id),
        )
        return replace(page, items=tuple(await self._loader.load_many(session, list(page.items))))

    async def list_summaries(
        self,
        *,
        statuses: frozenset[BuildStatus],
        filters: BuildListFilters = EMPTY_BUILD_FILTERS,
        submitter_account_id: int | None = None,
        sort: BuildListSort = BuildListSort.ID,
        selector: PageSelector = FIRST_PAGE,
        page_size: int,
    ) -> Page[PublicBuildSummary]:
        """Summarize the page `list_page` would load."""
        page = await self.list_entries(
            statuses=statuses,
            filters=filters,
            submitter_account_id=submitter_account_id,
            sort=sort,
            selector=selector,
            page_size=page_size,
        )
        return Page(tuple(entry.summary for entry in page.items), page.total, page.next, page.prev)

    async def list_entries(
        self,
        *,
        statuses: frozenset[BuildStatus],
        filters: BuildListFilters = EMPTY_BUILD_FILTERS,
        submitter_account_id: int | None = None,
        sort: BuildListSort = BuildListSort.ID,
        selector: PageSelector = FIRST_PAGE,
        page_size: int,
    ) -> Page[ListedBuild]:
        """Return the page `list_page` would load, as summaries with their access facts."""
        listing = filter_build_listing(
            select(Build.id), statuses=statuses, submitter_account_id=submitter_account_id, filters=filters
        )
        page = await _build_order(sort).page(
            self._active_session(),
            listing,
            selector,
            page_size=page_size,
            total=await self.count(statuses=statuses, filters=filters, submitter_account_id=submitter_account_id),
        )
        by_id = await self._summaries(page.items, approved_only=False)
        # A build deleted since the page query is left out.
        return replace(page, items=tuple(by_id[id] for id in page.items if id in by_id))

    async def count(
        self,
        *,
        statuses: frozenset[BuildStatus],
        filters: BuildListFilters = EMPTY_BUILD_FILTERS,
        submitter_account_id: int | None = None,
    ) -> int:
        """Count the builds a listing can display under a visibility policy."""
        if not statuses:
            return 0
        session = self._active_session()
        statement = filter_build_listing(
            select(func.count()).select_from(Build),
            statuses=statuses,
            submitter_account_id=submitter_account_id,
            filters=filters,
        )
        return await session.scalar(statement) or 0

    async def tag_choices(
        self, statuses: frozenset[BuildStatus], submitter_account_id: int | None, filters: BuildListFilters
    ) -> BuildTagChoices:
        session = self._active_session()
        definitions = (
            await session.scalars(
                select(TagDefinition)
                .where(~TagDefinition.withdrawn, TagDefinition.moderation_status == "approved")
                .order_by(TagDefinition.display_name, TagDefinition.id)
            )
        ).all()
        kinds = dict(
            (
                await session.execute(
                    select(TagDefinition.id, TagDefinition.semantic_kind).where(TagDefinition.id.in_(filters.tag_ids))
                )
            )
            .tuples()
            .all()
        )
        slug_kinds = dict(
            (
                await session.execute(
                    select(TagSlug.slug, TagDefinition.semantic_kind)
                    .join(TagDefinition, TagDefinition.id == TagSlug.tag_id)
                    .where(TagSlug.slug.in_(filters.tag_slugs))
                )
            )
            .tuples()
            .all()
        )
        available: dict[BuildListFilters, set[int]] = {}
        options = {}
        for kind in TagSemanticKind:
            others = replace(
                filters,
                tag_ids=tuple(i for i in filters.tag_ids if kinds.get(i) != kind),
                tag_slugs=tuple(slug for slug in filters.tag_slugs if slug_kinds.get(slug) != kind),
            )
            if others not in available:
                builds = filter_build_listing(
                    select(Build.id), statuses=statuses, submitter_account_id=submitter_account_id, filters=others
                )
                used = select(TagAssignment.tag_id).where(TagAssignment.build_id.in_(builds)).cte(recursive=True)
                # Selecting a parent also lists builds tagged with any descendant.
                used = used.union(
                    select(TagRelation.target_tag_id)
                    .join(used, TagRelation.source_tag_id == used.c.tag_id)
                    .where(TagRelation.relation_kind == "is_a")
                )
                available[others] = set(await session.scalars(select(used.c.tag_id)))
            options[kind] = tuple(
                BuildTagChoice(
                    tag.slug,
                    tag.display_name,
                    cast(RestrictionTypeLiteral | None, tag.restriction_type),
                    tag.id in available[others],
                )
                for tag in definitions
                if tag.semantic_kind == kind
            )
        return BuildTagChoices(
            options[TagSemanticKind.PATTERN], options[TagSemanticKind.RESTRICTION], options[TagSemanticKind.SHOWCASE]
        )

    async def opening_choices(self, filters: BuildListFilters) -> tuple[OpeningChoice, ...]:
        """The suggested openings among the approved builds `filters` lists, whatever their opening."""
        entrance, door = Entrance.__table__, Door.__table__
        rows = filter_build_listing(
            select(
                entrance.c.door_width.label("width"),
                entrance.c.door_height.label("height"),
                func.coalesce(entrance.c.door_depth, 1).label("depth"),
                func.coalesce(door.c.orientation.in_(FLIPPABLE_ORIENTATIONS), false()).label("flippable"),
                Build.id.label("build_id"),
            )
            .select_from(Build)
            .join(entrance, entrance.c.build_id == Build.id)
            .join(door, door.c.build_id == Build.id),
            statuses=frozenset({BuildStatus.APPROVED}),
            submitter_account_id=None,
            filters=replace(filters, door_opening=ANY_DOOR_OPENING),
        )
        return await count_opening_choices(self._active_session(), rows.subquery())

    async def creator_builds(self, filters: BuildListFilters) -> CreatorBuilds:
        session = self._active_session()
        query = filter_build_listing(
            select(Build.id),
            statuses=frozenset({BuildStatus.APPROVED}),
            submitter_account_id=None,
            filters=filters,
        )
        dated = query.add_columns(func.extract("year", func.coalesce(Build.completion_at, Build.submission_time)))
        years: dict[int, int] = defaultdict(int)
        ids = []
        for build_id, year in await session.execute(dated):
            ids.append(build_id)
            if year is not None:
                years[int(year)] += 1
        return CreatorBuilds(
            tuple(ids),
            tuple(CreatorYear(year, count) for year, count in sorted(years.items())),
            await self._collaborators(session, ids, filters),
        )

    @staticmethod
    async def _collaborators(
        session: AsyncSession, build_ids: Sequence[int], filters: BuildListFilters
    ) -> tuple[CreatorCollaborator, ...]:
        """Rank the other people credited on `build_ids` by how many of those builds they share.

        A person is their public account, else their alias, else their lowercased name, so
        one person credited under several names counts once. Credits matching the listing's
        own account or name filter are the subject, not collaborators. Each person shows
        the name printed on their newest shared build.
        """
        if not build_ids:
            return ()
        # A retired public ID still filters the listing, but credits carry the current one.
        public_ids = public_account_ids()
        subjects = set(
            await session.scalars(
                select(Account.public_account_id)
                .join(public_ids, public_ids.c.account_id == Account.id)
                .where(public_ids.c.public_id.in_(filters.public_account_ids))
            )
        )
        shared: dict[object, set[int]] = defaultdict(set)
        names: dict[object, tuple[str, uuid.UUID | None]] = {}
        # Newest build first, so the first name seen for a person is their latest.
        rows = await session.execute(
            BuildLoader.credit_rows(build_ids)
            .order_by(None)
            .order_by(BuildCredit.build_id.desc(), BuildCredit.position)
        )
        for credit, _, public_id in rows:
            if public_id in subjects or credit.alias_id in filters.creator_name_ids:
                continue
            person = public_id or credit.alias_id or credit.name.casefold()
            shared[person].add(credit.build_id)
            names.setdefault(person, (credit.name, public_id))
        ranked = sorted(shared, key=lambda person: (-len(shared[person]), names[person][0].casefold()))
        return tuple(
            CreatorCollaborator(names[person][0], names[person][1], len(shared[person]))
            for person in ranked[:COLLABORATORS_SHOWN]
        )

    async def count_creators(self) -> int:
        """Count the distinct people credited as creators or designers on approved builds, as cards list them.

        A credit counts as its public account when it has one, so one person credited
        under several names or identities counts once. Other credits count by alias,
        then provider subject, then lowercased name.
        """
        public = attributed_credits()
        account = (
            select(func.min(public.c.account_id))
            .where(public.c.build_id == BuildCredit.build_id, public.c.position == BuildCredit.position)
            .correlate(BuildCredit)
            .scalar_subquery()
        )
        person = func.coalesce(
            literal("account:") + account.cast(String),
            "alias:" + BuildCredit.alias_id.cast(String),
            BuildCredit.kind.cast(String) + ":" + BuildCredit.subject,
            "name:" + func.lower(BuildCredit.name),
        )
        statement = (
            select(func.count(func.distinct(person)))
            .select_from(BuildCredit)
            .join(Build, Build.id == BuildCredit.build_id)
            .where(
                Build.submission_status == BuildStatus.APPROVED,
                BuildCredit.role.in_((CreditRole.CREATOR, CreditRole.DESIGNER)),
            )
        )
        return await self._active_session().scalar(statement) or 0

    async def next_attachment_review(self, after: int) -> int | None:
        builds = Build.__table__.c
        return await self._active_session().scalar(
            select(builds.id)
            .where(
                builds.id > after,
                builds.submission_status == BuildStatus.APPROVED,
                func.jsonb_typeof(builds.extra_info["attachment_failures"]) == "array",
                builds.extra_info["attachment_failures"][0].is_not(None),
            )
            .order_by(builds.id)
            .limit(1)
        )

    async def list_for_source_message(self, message_id: int) -> Sequence[BuildAccess]:
        """Return the builds linked to the message, in ascending ID order."""
        return await self._access(
            select(Build.id)
            .join(BuildSourceMessage, BuildSourceMessage.build_id == Build.id)
            .where(BuildSourceMessage.message_id == message_id)
            .order_by(Build.id)
        )

    async def get_access(self, build_ids: Sequence[int]) -> Sequence[BuildAccess]:
        """Return the visibility facts of the builds that exist, in ascending ID order."""
        return await self._access(select(Build.id).where(Build.id.in_(build_ids)).order_by(Build.id))

    async def _access(self, statement: Select[int]) -> Sequence[BuildAccess]:
        rows = await self._active_session().execute(
            statement.add_columns(Build.submission_status, Build.submitter_account_id)
        )
        return tuple(BuildAccess(*row) for row in rows)

    def editing(
        self,
        *,
        actor: BuildEditActor,
        source: str,
        operation: HistoryOperation = "edit",
        comment: str | None = None,
        correlation_kind: str | None = None,
        correlation_id: str | None = None,
    ) -> AbstractAsyncContextManager[None]:
        """Attribute every build mutation in this transaction, including other repositories.

        Open once before writing and commit inside or after the scope. Helpers use
        the existing scope; opening another scope in the transaction is rejected.
        """
        context = BuildEditContext.from_actor(
            actor,
            source=source,
            operation=operation,
            comment=comment,
            correlation_kind=correlation_kind,
            correlation_id=correlation_id,
        )
        return build_edit_scope(self._active_session(), context)

    async def save(self, build: Build) -> None:
        """Insert a new build or update an existing build in the caller's transaction.

        A None ID selects insertion. A supplied ID must already exist; this is not
        an upsert. Updates check the revision and reject changes to category,
        existing draft origin, or sponsor attribution.
        """
        build.edited_time = Instant.now()
        build.embedding = None

        session = self._active_session()
        # A release registered mid-save must see this build or vice versa.
        await session.execute(
            select(func.pg_advisory_xact_lock_shared(func.hashtextextended("build compatibility", 0)))
        )
        # ORM identity columns may still be None before flush.
        if build.id is None:  # pyright: ignore[reportUnnecessaryComparison]
            await self._insert(session, build)
            await session.flush()
        else:
            await self._update(session, build)
            await publish_domain_event(session, BuildEdited(build.id, build.revision))
        await self._refresh_compatibility(session, build.id)

    async def report_compatibility(
        self, build_id: int, version: str, *, compatible: bool, account_id: int, confirmed: bool
    ) -> None:
        session = self._active_session()
        await session.execute(
            select(func.pg_advisory_xact_lock_shared(func.hashtextextended("build compatibility", 0)))
        )
        present = await session.scalar(select(Build.id).where(Build.id == build_id).with_for_update())
        if present is None:
            raise BuildNotFoundError(build_id)
        (release,) = await self._get_versions(session, [version])
        outcome = "attested" if compatible else "incompatible"
        if not confirmed:
            query = pg_insert(BuildVersionReport).values(
                build_id=build_id,
                version_id=release.id,
                outcome=outcome,
                account_id=account_id,
                status=VersionResultStatus.PENDING,
            )
            await session.execute(
                query.on_conflict_do_update(
                    index_elements=["build_id", "version_id", "account_id"],
                    index_where=text("status = 'pending'"),
                    set_={"outcome": outcome, "reported_at": func.now()},
                )
            )
            return
        session.add(
            BuildVersionReport(build_id=build_id, version_id=release.id, outcome=outcome, account_id=account_id)
        )
        await session.flush()
        await self._refresh_compatibility(session, build_id)

    async def pending_version_results(
        self, build_id: int | None, offset: int = 0, limit: int | None = None
    ) -> list[PendingVersionResults]:
        """Tally unconfirmed results per build and release, oldest first."""
        works = func.count().filter(BuildVersionReport.outcome == "attested")
        query = (
            select(BuildVersionReport.build_id, Version, works, func.count() - works)
            .join(Version, BuildVersionReport.version_id == Version.id)
            .where(BuildVersionReport.status == VersionResultStatus.PENDING)
            .group_by(BuildVersionReport.build_id, Version.id)
            .order_by(func.min(BuildVersionReport.id))
            .offset(offset)
            .limit(limit)
        )
        if build_id is not None:
            query = query.where(BuildVersionReport.build_id == build_id)
        rows = await self._active_session().execute(query)
        return [PendingVersionResults(build, version.name, works, fails) for build, version, works, fails in rows]

    async def version_result_page(self, selector: PageSelector, page_size: int) -> Page[PendingVersionResults]:
        report = BuildVersionReport
        groups = (
            select(
                report.build_id,
                report.version_id,
                func.min(report.id).label("oldest"),
                func.count().filter(report.outcome == "attested").label("works"),
                func.count().filter(report.outcome != "attested").label("fails"),
            )
            .where(report.status == VersionResultStatus.PENDING)
            .group_by(report.build_id, report.version_id)
            .subquery()
        )
        session = self._active_session()
        total = await session.scalar(select(func.count()).select_from(groups))
        key = groups.c.oldest
        page = await KeysetOrder("versions_oldest", key, key, descending=False).page(
            session,
            select(groups.c.build_id, Version, groups.c.works, groups.c.fails).join(
                Version, groups.c.version_id == Version.id
            ),
            selector,
            page_size=page_size,
            total=total or 0,
        )
        items = tuple(PendingVersionResults(b, v.name, w, f) for b, v, w, f in page.items)
        return Page(items, page.total, page.next, page.prev)

    async def settle_version_results(
        self, build_id: int, version: str, *, compatible: bool | None, reviewer_id: int
    ) -> list[int | None]:
        """Confirm the pending results that say `compatible`, reject the rest, and return their reporters.

        None rejects every pending result. A reporter is None once their account is deleted.
        """
        session = self._active_session()
        await session.execute(
            select(func.pg_advisory_xact_lock_shared(func.hashtextextended("build compatibility", 0)))
        )
        (release,) = await self._get_versions(session, [version])
        agrees = BuildVersionReport.outcome == ("attested" if compatible else "incompatible")
        status = (
            VersionResultStatus.REJECTED
            if compatible is None
            else case((agrees, VersionResultStatus.CONFIRMED.value), else_=VersionResultStatus.REJECTED.value)
        )
        settled = await session.execute(
            update(BuildVersionReport)
            .where(
                BuildVersionReport.build_id == build_id,
                BuildVersionReport.version_id == release.id,
                BuildVersionReport.status == VersionResultStatus.PENDING,
            )
            .values(status=status, reviewer_id=reviewer_id)
            .returning(BuildVersionReport.account_id)
            .execution_options(synchronize_session=False)
        )
        reporters = list(settled.scalars())
        await self._refresh_compatibility(session, build_id)
        return reporters

    async def _refresh_compatibility(self, session: AsyncSession, build_id: int) -> None:
        await session.execute(select(func.refresh_build_compatibility(build_id)))
        await self._validate_tag_editions(session, build_id)

    @staticmethod
    async def _validate_tag_editions(session: AsyncSession, build_id: int) -> None:
        scoped = (
            await session.scalars(
                select(TagDefinition)
                .join(TagAssignment, TagAssignment.tag_id == TagDefinition.id)
                .where(TagAssignment.build_id == build_id, TagDefinition.edition.is_not(None))
                .order_by(TagDefinition.id)
            )
        ).all()
        if scoped:
            spec = await session.scalar(select(Build.version_spec).where(Build.id == build_id))
            editions = await session.scalars(
                select(Version.edition)
                .join(BuildCompatibleVersion, BuildCompatibleVersion.version_id == Version.id)
                .where(BuildCompatibleVersion.build_id == build_id)
                .distinct()
            )
            validate_tag_editions(scoped, BuildEditions.from_compatibility(spec, editions))

    async def change_category(self, current: Build, target: Build) -> int:
        """Replace a locked subtype in the active attributed build-edit transaction."""
        assert current.id == target.id and current.category is not target.category
        session = self._active_session()
        builds = cast(Table, Build.__table__)
        current_type = cast(Table, type(current).__table__)
        target_type = cast(Table, type(target).__table__)
        # Hold the subtype row against new FK references before taking the snapshot.
        await session.execute(
            select(current_type.c.build_id).where(current_type.c.build_id == current.id).with_for_update()
        )
        await session.execute(select(func.capture_build_edit(current.id)))
        revision = (
            await session.execute(
                update(builds)
                .where(builds.c.id == current.id, builds.c.revision == current.revision)
                .values(
                    category=target.category, revision=builds.c.revision + 1, edited_time=Instant.now(), embedding=None
                )
                .returning(builds.c.revision)
            )
        ).scalar_one_or_none()
        if revision is None:
            raise BuildRevisionMismatchError(current.id, expected=current.revision)
        # The deferred subtype constraint permits the short interval while the
        # parent has its new discriminator but still has the old subtype row.
        # Delete through the highest subtype row so the door FK cascades.
        source = cast(Table, Entrance.__table__) if isinstance(current, Entrance) else current_type
        await session.execute(delete(source).where(source.c.build_id == current.id))
        tables = (cast(Table, Entrance.__table__), target_type) if isinstance(target, Door) else (target_type,)
        for table in tables:
            values = {
                column.key: current.id if column.key == "build_id" else getattr(target, column.key)
                for column in table.columns
            }
            await session.execute(table.insert().values(values))
        session.expunge(current)
        await publish_domain_event(session, BuildEdited(current.id, revision))
        return revision

    async def _insert(self, session: AsyncSession, build: Build) -> None:
        """Insert a prepared build within the caller's transaction, including its database events."""
        if build.id is not None:  # pyright: ignore[reportUnnecessaryComparison]
            message = "Transactional insertion requires a new build."
            raise InvalidStateError(message)
        build.edited_time = Instant.now()
        submitter_account_id = await self._resolve_submitter_account_id(session, build)
        build.submitter_account_id = submitter_account_id
        build.submission_status = build.submission_status or BuildStatus.PENDING
        build.ai_generated = build.ai_generated or False
        build.display_name = _normalize_display_name(build.display_name)
        if build.source_messages:
            build.submission_time = Instant.from_timestamp(
                snowflake_timestamp_ms(build.source_messages[0].id), unit="millisecond"
            )
        else:
            build.submission_time = build.submission_time or build.edited_time
        if build.completion_at is None and not (build.completion_time or "").strip():
            build.completion_at = build.submission_time
        for name, value in zip(
            (
                "sponsor_installation_id",
                "sponsor_display_name",
                "sponsor_address",
                "sponsor_description",
                "sponsor_website_url",
            ),
            _sponsor_values(build),
            strict=True,
        ):
            setattr(build, name, value)
        sql_build = build
        build.links = list(build.links)
        session.add(sql_build)
        # Relationship lookups issue SELECTs. Delay autoflush until the build and
        # all its assignments are ready to be written together.
        with session.no_autoflush:
            await self._store_source_snapshots(build, session)
            await self._setup_relationships(build, session, sql_build)
        await session.flush()
        await self._sync_source_messages(build, session, store_snapshots=False)
        if (attestation := build.compatibility_attestation) is not None:
            (version,) = await self._get_versions(session, [attestation.version])
            session.add(
                BuildVersionReport(
                    build_id=build.id,
                    version_id=version.id,
                    outcome="attested",
                    account_id=build.submitter_account_id,
                    server_key=attestation.server_key,
                    server_only=attestation.server_only,
                )
            )
            await session.flush()

    async def _update(self, session: AsyncSession, build: Build) -> None:
        """Update a prepared build and its events within the caller's transaction."""
        assert build.id is not None
        if build.submission_status is None:
            msg = "Submission status must be set for existing builds."
            raise InvalidStateError(msg, context={"build_id": build.id})
        if build.submitter_account_id is None:
            msg = "Submitter account ID must be set for existing builds."
            raise InvalidStateError(msg, context={"build_id": build.id})

        # Child-only edits must capture the old revision before the ORM advances the root.
        # Otherwise the deferred audit trigger advances it again after edit receipts are written.
        with session.no_autoflush:
            await session.execute(select(func.capture_build_edit(build.id)))

        statement = (
            select(Build).where(Build.id == build.id).options(*_write_load_options()).with_for_update(of=Build.id)
        )
        sql_build = (await session.execute(statement)).scalar_one()
        if sql_build.revision != build.revision:
            raise BuildRevisionMismatchError(
                build.id,
                expected=build.revision,
                current=sql_build.revision,
            )
        submitter_account_id = await self._resolve_submitter_account_id(session, build)
        if sql_build.category != build.category:
            msg = "A persisted build's category cannot be changed."
            raise InvalidBuildError(msg, context={"build_id": build.id})
        if (
            sql_build.source_submission_draft_id is not None
            and build.source_submission_draft_id != sql_build.source_submission_draft_id
        ):
            msg = "A build's source submission draft cannot be changed."
            raise InvalidStateError(msg, context={"build_id": build.id})
        if _sponsor_columns(sql_build) != _sponsor_values(build):
            msg = "A build's sponsor attribution cannot be changed."
            raise InvalidStateError(msg, context={"build_id": build.id})
        build.submitter_account_id = submitter_account_id
        build.display_name = _normalize_display_name(build.display_name)
        build.ai_generated = build.ai_generated or False
        build.edited_time = build.edited_time or Instant.now()
        # A detached edit cannot change the repository lease or the creation timestamp.
        for name in ("locked_at", "lock_token", "lock_expires_at", "submission_time"):
            setattr(build, name, getattr(sql_build, name))
        for name, value in zip(
            (
                "sponsor_installation_id",
                "sponsor_display_name",
                "sponsor_address",
                "sponsor_description",
                "sponsor_website_url",
            ),
            _sponsor_values(build),
            strict=True,
        ):
            setattr(build, name, value)
        try:
            with session.no_autoflush:
                previous_credits = tuple(sql_build.build_credits)
                sql_build = await session.merge(build)
                await self._setup_relationships(build, session, sql_build, previous_credits)
                # JSON edits are replacement writes, including nested edits made during preparation.
                sql_build.extra_info = cast(Info, dict(build.extra_info))
                flag_modified(sql_build, "extra_info")
                await self._sync_source_messages(build, session)
            await session.flush()
        except StaleDataError as error:
            raise BuildRevisionMismatchError(build.id, expected=build.revision) from error
        build.revision = sql_build.revision

    async def _resolve_submitter_account_id(self, session: AsyncSession, build: Build) -> int:
        """Require a supplied account ID that already exists."""
        if build.submitter_account_id is None:
            msg = "Submitter account ID must be set for new builds."
            raise InvalidStateError(msg, context={"resource": "build"})
        account_exists = await session.scalar(select(Account.id).where(Account.id == build.submitter_account_id))
        if account_exists is None:
            msg = "Submitter account does not exist."
            raise InvalidStateError(
                msg,
                context={"resource": "build", "submitter_account_id": build.submitter_account_id},
            )
        return build.submitter_account_id

    async def _setup_relationships(
        self, build: Build, session: AsyncSession, sql_build: Build, previous_credits: Sequence[BuildCredit] = ()
    ) -> None:
        """Rebuild creator, version, and tag relationships from the prepared build."""
        sql_build.build_versions = []
        names = {fold_creator_name(credit.name): credit.name for credit in build.credits}
        aliases = dict(zip(names, await self._get_or_create_aliases(session, list(names.values())), strict=True))
        proposed_ids = {
            credit.proposed_account_id for credit in build.credits if credit.proposed_account_id is not None
        }
        accounts = {}
        if proposed_ids:
            if build.submission_status is not BuildStatus.PENDING:
                msg = "Account nominations require a pending submission."
                raise InvalidBuildError(msg)
            accounts = dict(
                (
                    await session.execute(
                        select(Account.public_account_id, Account.id)
                        .outerjoin(AccountProfile, AccountProfile.account_id == Account.id)
                        .where(Account.public_account_id.in_(proposed_ids), AccountProfile.hidden.is_not(True))
                    )
                )
                .tuples()
                .all()
            )
            if accounts.keys() != proposed_ids:
                msg = "A nominated profile is unavailable."
                raise InvalidBuildError(msg)
        by_id = {row.id: row for row in previous_credits}
        by_value: dict[Credit, list[BuildCredit]] = defaultdict(list)
        reserved = {credit.credit_id for credit in build.credits if credit.credit_id is not None}
        for row in reversed(previous_credits):
            if row.id not in reserved:
                by_value[row.to_credit()].append(row)

        rows = []
        for position, credit in enumerate(build.credits):
            if credit.credit_id is None:
                matches = by_value[replace(credit, proposed_account_id=None)]
                row = matches.pop() if matches else BuildCredit(position=position, name=credit.name)
            else:
                existing = by_id.pop(credit.credit_id, None)
                if existing is None:
                    msg = "Unknown or repeated credit ID for this build."
                    raise InvalidBuildError(msg)
                row = existing
            row.position = position
            row.name = credit.name
            row.kind = credit.kind
            row.username = credit.username
            row.subject = credit.subject
            row.role = credit.role
            row.attribution = credit.attribution
            row.source_message_id = credit.source_message_id
            row.alias_id = aliases[fold_creator_name(credit.name)]
            row.proposed_account_id = accounts[credit.proposed_account_id] if credit.proposed_account_id else None
            rows.append(row)
        sql_build.build_credits = rows

        await self._setup_tag_assignments(build, session, sql_build)

        version_objects = await self._get_versions(session, build.versions)
        sql_build.build_versions.extend(BuildVersion(version_id=version.id) for version in version_objects)

    async def _setup_tag_assignments(
        self,
        build: Build,
        session: AsyncSession,
        sql_build: Build,
    ) -> None:
        """Rebuild assignments against current tag definitions.

        Tag names must already be resolved by apply_build_tags. Reject
        missing definitions and definitions whose value type changed during editing.
        """
        assignments = list(build.tags)
        sql_build.tags = []
        if not assignments:
            return

        definitions = {
            definition.id: definition
            for definition in (
                await session.scalars(
                    select(TagDefinition)
                    .options(*definition_display_options())
                    .where(TagDefinition.id.in_({assignment.definition.id for assignment in assignments}))
                )
            ).all()
        }
        missing = sorted({assignment.definition.id for assignment in assignments} - definitions.keys())
        if missing:
            msg = f"Unknown tag definition IDs: {missing}"
            raise InvalidBuildError(msg, context={"build_id": build.id, "tag_ids": missing})

        units = {unit.key: unit for unit in await session.scalars(select(UnitDefinition))}

        for assignment in assignments:
            definition = definitions[assignment.definition.id]
            if definition.value_type != assignment.definition.value_type:
                msg = f"Tag {definition.stable_key} value type changed while the build was being edited."
                raise InvalidBuildError(msg, context={"tag_id": definition.id})
            sql_build.tags.append(
                TagAssignment(
                    definition=definition,
                    value=assignment.value,
                    display_unit=(
                        assignment.display_unit
                        if assignment.display_unit in units
                        and definition.canonical_unit_definition is not None
                        and units[assignment.display_unit].dimension == definition.canonical_unit_definition.dimension
                        else None
                    ),
                    display_order=assignment.display_order,
                    evidence=assignment.evidence,
                    origin=assignment.origin,
                    created_by_account_id=build.submitter_account_id,
                )
            )

    @staticmethod
    async def _get_or_create_aliases(session: AsyncSession, igns: list[str]) -> list[int]:
        """Resolve creator credits, creating names not already known.

        Trim names, skip blanks, and deduplicate by normalized spelling while
        preserving input order. The unique constraint and conflict handling let
        concurrent submissions reuse the same alias. The column default derives
        normalized_name from name.
        """
        alias_ids: list[int] = []
        seen: set[str] = set()
        for ign in igns:
            name = ign.strip()
            folded = fold_creator_name(name)
            if not folded or folded in seen:
                continue
            seen.add(folded)

            alias_id = await session.scalar(select(CreatorAlias.id).where(CreatorAlias.normalized_name == folded))
            if alias_id is None:
                result = await session.execute(
                    pg_insert(CreatorAlias)
                    .values(name=name)
                    .on_conflict_do_nothing(index_elements=[CreatorAlias.normalized_name])
                    .returning(CreatorAlias.id)
                )
                alias_id = result.scalar_one_or_none()
            if alias_id is None:
                # Lost the insert race against a concurrent submission naming the same creator.
                alias_id = (
                    await session.execute(select(CreatorAlias.id).where(CreatorAlias.normalized_name == folded))
                ).scalar_one()
            alias_ids.append(alias_id)

        return alias_ids

    @staticmethod
    async def _get_versions(session: AsyncSession, version_strings: list[str]) -> list[Version]:
        """Resolve canonical version names, raising InvalidBuildError for unknown names."""
        qvn = func.get_quantified_version_names().table_valued("id", "quantified_name").alias("qvn")

        requested = set(version_strings)
        if not requested:
            return []
        # Fetch names and ORM entities together; a tiny set difference gives a
        # useful missing-name error without a second query or an input relation.
        stmt = (
            select(Version, qvn.c.quantified_name)
            .join(qvn, qvn.c.id == Version.id)
            .where(qvn.c.quantified_name.in_(requested))
        )
        matches = (await session.execute(stmt)).all()
        missing = sorted(requested - {name for _, name in matches})
        if missing:
            msg = f"Unknown canonical Minecraft versions: {missing}"
            raise InvalidBuildError(msg, context={"versions": missing})
        return list({version.id: version for version, _ in matches}.values())

    @staticmethod
    async def _store_source_snapshots(build: Build, session: AsyncSession) -> None:
        """Store evidence before inserting credits that reference its message IDs."""
        snapshots = [source for source in build.source_messages if isinstance(source, MessageSnapshot)]
        await ensure_server_settings(session, (snapshot.guild_id for snapshot in snapshots))
        for snapshot in snapshots:
            assert snapshot.author_id is not None, "A source message must record its author."
            await session.execute(
                pg_insert(Message)
                .values(
                    id=snapshot.id,
                    guild_id=snapshot.guild_id,
                    channel_id=snapshot.channel_id,
                    author_id=snapshot.author_id,
                    content=snapshot.content,
                    created_at=snapshot.created_at,
                    observed_at=Instant.now(),
                )
                .on_conflict_do_nothing(index_elements=[Message.id])
            )

    @staticmethod
    async def _sync_source_messages(build: Build, session: AsyncSession, *, store_snapshots: bool = True) -> None:
        """Replace the build's ordered links to its source messages.

        Snapshots, which a new build carries from its draft, are recorded first if
        the message is not stored yet. An existing row is left alone: it may hold a
        later edit or deletion, and other features read it too. Plain references must
        point at stored messages. Write here instead of through MessageService so the
        messages and the build's links commit together.
        """
        assert build.id is not None
        await session.execute(delete(BuildSourceMessage).where(BuildSourceMessage.build_id == build.id))
        if not build.source_messages:
            return

        if store_snapshots:
            await PostgresBuildRepository._store_source_snapshots(build, session)

        await session.execute(
            pg_insert(BuildSourceMessage).values(
                [
                    {"build_id": build.id, "message_id": source.id, "position": position}
                    for position, source in enumerate(build.source_messages)
                ]
            )
        )

    async def approve(self, build: Build) -> None:
        """Mark a persisted build approved, checking and advancing its revision."""
        if build.id is None:  # pyright: ignore[reportUnnecessaryComparison]
            msg = "Build ID is missing."
            raise InvalidStateError(msg, context={"operation": "approve"})

        await self._set_status(build, BuildStatus.APPROVED, operation="approve")

    async def reject(self, build: Build) -> None:
        """Mark a persisted build rejected, checking and advancing its revision."""
        if build.id is None:  # pyright: ignore[reportUnnecessaryComparison]
            msg = "Build ID is missing."
            raise InvalidStateError(msg, context={"operation": "reject"})

        await self._set_status(build, BuildStatus.REJECTED, operation="reject")

    async def get_submission_for_update(self, submission_id: uuid.UUID) -> BuildSubmission | None:
        """Lock the review target before its submission, as moderation and vote closure do."""
        session = self._active_session()
        target = (
            await session.execute(
                select(BuildSubmission.build_id, BuildSubmission.edit_vote_id).where(
                    BuildSubmission.id == submission_id
                )
            )
        ).one_or_none()
        if target is None:
            return None
        await session.scalar(select(Build.id).where(Build.id == target.build_id).with_for_update())
        if target.edit_vote_id is not None:
            await session.scalar(select(VoteSession.id).where(VoteSession.id == target.edit_vote_id).with_for_update())
        return await session.scalar(
            select(BuildSubmission).where(BuildSubmission.id == submission_id).with_for_update()
        )

    async def set_status(self, build: Build, status: BuildStatus, *, feedback: str | None = None) -> None:
        """Write a review status, including PENDING when undoing a decision."""
        await self._set_status(build, status, operation="review")
        await self._active_session().execute(
            update(BuildSubmission)
            .where(BuildSubmission.build_id == build.id, BuildSubmission.edit_vote_id.is_(None))
            .values(feedback=feedback)
        )

    async def _set_status(self, build: Build, status: BuildStatus, *, operation: str) -> None:
        assert build.id is not None
        edited_time = Instant.now()
        session = self._active_session()
        statement = (
            update(Build)
            .where(Build.id == build.id, Build.revision == build.revision)
            .values(
                submission_status=status,
                revision=Build.revision + 1,
                edited_time=edited_time,
            )
        )
        updated = (
            await session.execute(statement.returning(Build.submission_status, Build.revision, Build.edited_time))
        ).one_or_none()
        if updated is None:
            current_revision = await session.scalar(select(Build.revision).where(Build.id == build.id))
            if current_revision is not None:
                raise BuildRevisionMismatchError(build.id, expected=build.revision, current=current_revision)
            msg = f"Failed to {operation} submission in the database."
            raise PersistenceError(msg, context={"build_id": build.id, "operation": operation})
        if status is BuildStatus.APPROVED:
            await session.execute(
                update(BuildCredit)
                .where(BuildCredit.build_id == build.id, BuildCredit.proposed_account_id.is_not(None))
                .values(account_id=BuildCredit.proposed_account_id, account_source="reviewed", proposed_account_id=None)
            )
        for name, value in zip(("submission_status", "revision", "edited_time"), updated, strict=True):
            set_committed_value(build, name, value)

    async def get_builds_by_id(self, build_ids: list[int]) -> list[Build | None]:
        """Return one entry per requested ID, using None for missing builds."""
        if len(build_ids) == 0:
            return []

        session = self._active_session()
        stmt = select(Build).options(*_mapper_load_options()).where(Build.id.in_(build_ids))
        result = await session.execute(stmt)
        sql_builds = list(result.unique().scalars().all())
        by_id = {build.id: build for build in await self._loader.load_many(session, sql_builds)}
        return [by_id.get(build_id) for build_id in build_ids]


def _split_tag_value(
    assignment: TagAssignment,
) -> tuple[Decimal | None, str | None, bool | None]:
    value_type = assignment.definition.value_type
    value = assignment.value
    if value_type is TagValueType.NONE and value is None:
        return None, None, None
    if value_type is TagValueType.NUMERIC and isinstance(value, Decimal):
        return value, None, None
    if value_type is TagValueType.TEXT and isinstance(value, str):
        return None, value, None
    if value_type is TagValueType.BOOLEAN and isinstance(value, bool):
        return None, None, value
    msg = f"Tag {assignment.definition.stable_key} expects a {value_type.value} value."
    raise InvalidBuildError(msg, context={"tag_id": assignment.definition.id})


def _normalize_display_name(value: str | None) -> str | None:
    if value is None:
        return None
    normalized = value.strip()
    if not normalized:
        return None
    if len(normalized) > 120:
        msg = "Build display names cannot exceed 120 characters."
        raise InvalidBuildError(msg, context={"length": len(normalized)})
    return normalized


def _sponsor_columns(build: Build) -> tuple[uuid.UUID | None, str | None, str | None, str | None, str | None]:
    return (
        build.sponsor_installation_id,
        build.sponsor_display_name,
        build.sponsor_address,
        build.sponsor_description,
        build.sponsor_website_url,
    )


def _sponsor_values(build: Build) -> tuple[uuid.UUID | None, str | None, str | None, str | None, str | None]:
    if build.sponsor is None:
        return (None, None, None, None, None)
    return (
        build.sponsor.installation_id,
        build.sponsor.display_name,
        build.sponsor.address,
        build.sponsor.description,
        build.sponsor.website_url,
    )


def _build_order(sort: BuildListSort) -> KeysetOrder:
    """Return the keyset order a build listing displays in."""
    match sort:
        case BuildListSort.ID:
            return KeysetOrder(sort, Build.id, Build.id, descending=True)
        case BuildListSort.NEWEST:
            return KeysetOrder(sort, Build.submission_time, Build.id, descending=True)
        case BuildListSort.OLDEST:
            return KeysetOrder(sort, Build.submission_time, Build.id, descending=False)
        case BuildListSort.UPDATED:
            return KeysetOrder(sort, Build.edited_time, Build.id, descending=True)
        case BuildListSort.FASTEST_OPEN:
            entrances = Entrance.__table__.c
            opening = select(entrances.normal_opening_time).where(entrances.build_id == Build.id).scalar_subquery()
            return KeysetOrder(sort, opening, Build.id, descending=False)
        case BuildListSort.SMALLEST_VOLUME:
            return KeysetOrder(sort, Build.catalogue_volume_order(), Build.id, descending=False)
        case BuildListSort.TITLE:
            indexed = (
                select(SearchDocument.title)
                .where(SearchDocument.resource_kind == "build", SearchDocument.source_key == Build.id.cast(String))
                .scalar_subquery()
            )
            return KeysetOrder(
                sort, func.lower(func.coalesce(Build.display_name, indexed), type_=String), Build.id, descending=False
            )
