"""Read build catalogue projections and filtered listings."""

import uuid
from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from typing import Any, cast

from sqlalchemy import (
    ColumnElement,
    Select,
    String,
    case,
    false,
    func,
    literal,
    select,
    true,
)
from sqlalchemy import text as sql_text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload

from squid.core.accounts.infrastructure.attribution import attributed_credits, public_account_ids
from squid.core.accounts.models import Account, CreatorAlias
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
    Specialist,
    iteration_measurements,
    measurement_fields,
)
from squid.core.builds.application.unofficial_tags import UnofficialKind, UnofficialName
from squid.core.builds.domain import (
    ANY_DOOR_OPENING,
    EMPTY_BUILD_FILTERS,
    EXTENDER_DIRECTIONS,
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
from squid.core.builds.domain.expansion_evaluation import NormalizedExpansion
from squid.core.builds.domain.tags import normalize_tag_name
from squid.core.builds.errors import InvalidBuildError
from squid.core.builds.infrastructure.listing import count_opening_choices, filter_build_listing
from squid.core.builds.infrastructure.loading import BuildLoader
from squid.core.builds.models import (
    BUILD_CLASS_BY_CATEGORY,
    Build,
    BuildCompatibleVersion,
    BuildCredit,
    BuildLink,
    Door,
    Entrance,
    Extender,
)
from squid.core.errors import DataIntegrityError
from squid.core.pagination import FIRST_PAGE, Page, PageSelector
from squid.core.persistence.paging import KeysetOrder
from squid.core.search.domain import SearchRequest, SearchScope
from squid.core.search.infrastructure.repository import PostgresSearchBackend
from squid.core.search.models import SearchDocument
from squid.core.tags.domain import TagModerationStatus, TagSemanticKind
from squid.core.tags.infrastructure.loading import assignment_display_options
from squid.core.tags.models import (
    TagAssignment,
    TagDefinition,
    TagRelation,
    TagSlug,
)
from squid.core.versions.domain import ReleaseCatalogue
from squid.core.versions.infrastructure.catalogue import ReleaseSnapshot
from squid.core.versions.models import Version


def _public_summary_from_selected_row(
    row: Mapping[str, Any],
    *,
    retained_preview: PublicBuildPreview | None = None,
    credits: Sequence[Credit],
    versions: Sequence[str],
    catalogue: ReleaseCatalogue,
    links: Sequence[BuildLink],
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
        "release_declaration": row["release_declaration"],
        "version_spec": row["version_spec"],
        "timing_convention": row["timing_convention"],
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
        return PublicBuildSummary.from_build(build, include_broader_tags=True)
    except InvalidBuildError as exc:
        msg = "A public build cannot be rendered from its persisted category metadata."
        raise DataIntegrityError(msg, context={"build_id": row["id"]}) from exc


class PostgresBuildQueries:
    __slots__ = ("_active_session", "_loader")

    def __init__(self, active_session: Callable[[], AsyncSession], *, media_base_url: str | None = None) -> None:
        self._active_session = active_session
        self._loader = BuildLoader(media_base_url)

    async def _listing[S: Select[*tuple[Any, ...]]](
        self,
        statement: S,
        *,
        statuses: frozenset[BuildStatus],
        submitter_account_id: int | None,
        filters: BuildListFilters,
    ) -> S:
        filters = await self._with_door_families(filters)
        if filters.query:
            request = SearchRequest(
                filters.query,
                scope=SearchScope.BUILDS,
                visible_statuses=frozenset(status.name.lower() for status in statuses),
            )
            keys = await PostgresSearchBackend(self._active_session).matching_keys(request)
            statement = statement.where(Build.id.cast(String).in_(keys))
        return filter_build_listing(
            statement, statuses=statuses, submitter_account_id=submitter_account_id, filters=filters
        )

    async def pick(self, query: str, day: str | None) -> int | None:
        listing = await self._listing(
            select(Build.id),
            statuses=frozenset({BuildStatus.APPROVED}),
            submitter_account_id=None,
            filters=BuildListFilters(query=query),
        )
        if day is None:
            listing = listing.order_by(func.random())
        else:
            illustrated = (
                select(BuildLink.url)
                .where(BuildLink.build_id == Build.id, BuildLink.media_type.in_(("image", "render")))
                .exists()
            )
            listing = listing.order_by(illustrated.desc(), func.md5(day + Build.id.cast(String)), Build.id)
        return await self._active_session().scalar(listing.limit(1))

    async def similar(self, source: Build) -> Sequence[PublicBuildSummary]:
        """Prefer the same opening, then shared tags and nearby dimensions."""
        listing = select(Build.id).where(
            Build.submission_status == BuildStatus.APPROVED,
            Build.category == source.category,
            Build.id != source.id,
        )
        if isinstance(source, Entrance) and source.door_width and source.door_height:
            entrance = Entrance.__table__.c
            same_opening = (
                select(entrance.build_id)
                .where(
                    entrance.build_id == Build.id,
                    entrance.door_width == source.door_width,
                    entrance.door_height == source.door_height,
                    func.coalesce(entrance.door_depth, 1) == (source.door_depth or 1),
                )
                .exists()
            )
            listing = listing.order_by(same_opening.desc())
        if source.tags:
            shared = (
                select(func.count())
                .where(
                    TagAssignment.build_id == Build.id,
                    TagAssignment.tag_id.in_([tag.tag_id for tag in source.tags]),
                )
                .scalar_subquery()
            )
            listing = listing.order_by(shared.desc())
        distance: ColumnElement[int] = literal(0)
        for column, value in ((Build.width, source.width), (Build.height, source.height), (Build.depth, source.depth)):
            if value is not None:
                distance = distance + case((column.is_(None), value + 1), else_=func.abs(column - value))
        ids = await self._active_session().scalars(listing.order_by(distance, Build.id.desc()).limit(5))
        return await self.get_public_summaries(tuple(ids))

    async def _with_door_families(self, filters: BuildListFilters) -> BuildListFilters:
        """`filters` with the families that compete at its exact opening, if it names one."""
        opening = filters.door_opening.exact
        if opening is None:
            return filters
        width, height, depth = opening
        rows = await self._active_session().execute(
            select(Door.id, Door.orientation, Door.parameterization).where(Door.parameterization.is_not(None))
        )
        families = []
        for build_id, orientation, parameterization in rows:
            assert parameterization is not None
            expansion = NormalizedExpansion.from_source(parameterization)
            flipped = orientation in FLIPPABLE_ORIENTATIONS and expansion.evaluate((height, width, depth)).competes
            if flipped or expansion.evaluate(opening).competes:
                families.append(build_id)
        return replace(filters, door_families=tuple(families))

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

    async def approved_measurements(self, build_id: int) -> dict[tuple[str, str], int | None] | None:
        builds, entrances, extenders = Build.__table__, Entrance.__table__, Extender.__table__
        columns = {column.key: column for table in (builds, entrances, extenders) for column in table.c}
        names = dict.fromkeys(name for category in BuildCategory for name in measurement_fields(category))
        row = (
            (
                await self._active_session().execute(
                    select(builds.c.category, *(columns[name].label(name) for name in names))
                    .select_from(
                        builds.outerjoin(entrances, entrances.c.build_id == builds.c.id).outerjoin(
                            extenders, extenders.c.build_id == builds.c.id
                        )
                    )
                    .where(builds.c.id == build_id, builds.c.submission_status == BuildStatus.APPROVED)
                )
            )
            .mappings()
            .one_or_none()
        )
        return (
            None
            if row is None
            else iteration_measurements(BuildCategory(row["category"]), cast(Mapping[str, Any], row))
        )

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
                .options(joinedload(BuildLink.mirror))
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
                        builds.c.release_declaration,
                        builds.c.version_spec.label("version_spec"),
                        builds.c.timing_convention.label("timing_convention"),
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

        credits, creator_accounts = await BuildLoader.load_credits(session, found_ids)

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
        for link in await session.scalars(
            select(BuildLink)
            .options(joinedload(BuildLink.mirror))
            .where(BuildLink.build_id.in_(found_ids), BuildLink.media_type.in_(("render", "image")))
            .order_by(BuildLink.build_id, BuildLink.url)
        ):
            links[link.build_id].append(link)

        assignments: dict[int, list[TagAssignment]] = defaultdict(list)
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
                    title_tags=title_tags[row["id"]],
                    assignments=assignments[row["id"]],
                ),
                BuildStatus(row["submission_status"]),
                row["submitter_account_id"],
                frozenset(creator_accounts[row["id"]] | {row["submitter_account_id"]}),
            )
            for row in rows
        }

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
        listing = await self._listing(
            select(Build), statuses=statuses, submitter_account_id=submitter_account_id, filters=filters
        )
        page = await _build_order(sort).page(
            session,
            listing.options(*BuildLoader.load_options()),
            selector,
            page_size=page_size,
            total=await self._active_session().scalar(
                listing.with_only_columns(func.count(), maintain_column_froms=True)
            )
            or 0,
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
        listing = await self._listing(
            select(Build.id), statuses=statuses, submitter_account_id=submitter_account_id, filters=filters
        )
        page = await _build_order(sort).page(
            self._active_session(),
            listing,
            selector,
            page_size=page_size,
            total=await self._active_session().scalar(
                listing.with_only_columns(func.count(), maintain_column_froms=True)
            )
            or 0,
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
        statement = await self._listing(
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
        scope = await self._listing(
            select(Build.id),
            statuses=statuses,
            submitter_account_id=submitter_account_id,
            filters=BuildListFilters(query=filters.query),
        )
        filters = replace(await self._with_door_families(filters), query="")

        def candidates(selection: BuildListFilters) -> Select[int]:
            return filter_build_listing(
                scope, statuses=statuses, submitter_account_id=submitter_account_id, filters=selection
            )

        patterns, pattern_match = filters.pattern_match.widened(filters.pattern_slugs)
        restrictions, restriction_match = filters.restriction_match.widened(filters.restriction_slugs)
        available: dict[BuildListFilters, set[int]] = {}
        options = {}
        for kind in TagSemanticKind:
            others = replace(
                filters,
                tag_ids=tuple(i for i in filters.tag_ids if kinds.get(i) != kind),
                tag_slugs=tuple(slug for slug in filters.tag_slugs if slug_kinds.get(slug) != kind),
            )
            if kind == TagSemanticKind.PATTERN:
                others = replace(others, pattern_slugs=patterns, pattern_match=pattern_match)
            elif kind == TagSemanticKind.RESTRICTION:
                others = replace(others, restriction_slugs=restrictions, restriction_match=restriction_match)
            if others not in available:
                builds = candidates(others)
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
        creator_builds = candidates(replace(filters, creator_name_ids=(), unattributed=False))
        creators = await session.execute(
            select(CreatorAlias.id, CreatorAlias.name)
            .where(CreatorAlias.id.in_(select(BuildCredit.alias_id).where(BuildCredit.build_id.in_(creator_builds))))
            .order_by(CreatorAlias.normalized_name, CreatorAlias.id)
        )
        door, extender = Door.__table__, Extender.__table__
        orientations = await session.scalars(
            select(door.c.orientation)
            .distinct()
            .where(
                door.c.orientation.is_not(None), door.c.build_id.in_(candidates(replace(filters, door_orientations=())))
            )
            .order_by(door.c.orientation)
        )
        directions = set(
            await session.scalars(
                select(extender.c.orientation)
                .distinct()
                .where(extender.c.build_id.in_(candidates(replace(filters, extender_directions=()))))
            )
        )
        return BuildTagChoices(
            options[TagSemanticKind.PATTERN],
            options[TagSemanticKind.RESTRICTION],
            options[TagSemanticKind.SHOWCASE],
            tuple(BuildTagChoice(str(id), name, None, available=True) for id, name in creators),
            tuple(orientations),
            tuple(direction for direction in EXTENDER_DIRECTIONS if direction in directions),
        )

    async def opening_choices(self, filters: BuildListFilters) -> tuple[OpeningChoice, ...]:
        """The suggested openings among the approved builds `filters` lists, whatever their opening."""
        entrance, door = Entrance.__table__, Door.__table__
        rows = await self._listing(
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

    async def specialists(self, filters: BuildListFilters) -> tuple[Specialist, ...]:
        """Find creators and designers in a specialty, grouping publicly linked aliases together."""
        candidates = await self._listing(
            select(Build.id),
            statuses=frozenset({BuildStatus.APPROVED}),
            submitter_account_id=None,
            filters=filters,
        )
        public = attributed_credits()
        alias = case((Account.id.is_(None), BuildCredit.alias_id))
        count = func.count(func.distinct(BuildCredit.build_id))
        name = func.min(func.coalesce(CreatorAlias.name, BuildCredit.name))
        query = (
            select(name, Account.public_account_id, alias, count)
            .select_from(BuildCredit)
            .outerjoin(
                public, (public.c.build_id == BuildCredit.build_id) & (public.c.position == BuildCredit.position)
            )
            .outerjoin(Account, Account.id == public.c.account_id)
            .outerjoin(CreatorAlias, CreatorAlias.id == BuildCredit.alias_id)
            .where(
                BuildCredit.build_id.in_(candidates),
                BuildCredit.role.in_((CreditRole.CREATOR, CreditRole.DESIGNER)),
                Account.id.is_not(None) | BuildCredit.alias_id.is_not(None),
            )
            .group_by(Account.public_account_id, alias)
            .order_by(count.desc(), name, Account.public_account_id, alias)
            .limit(25)
        )
        return tuple(Specialist(*row) for row in await self._active_session().execute(query))

    async def creator_builds(self, filters: BuildListFilters) -> CreatorBuilds:
        session = self._active_session()
        query = await self._listing(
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
        for credit in rows:
            public_id = credit.public_id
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

    async def unofficial_names(self, *, limit: int) -> Sequence[UnofficialName]:
        rows = await self._active_session().execute(
            sql_text(
                f"""
                WITH names AS ({_UNOFFICIAL_NAMES})
                SELECT kind, mode() WITHIN GROUP (ORDER BY name) AS name, count(DISTINCT build_id) AS builds
                FROM names GROUP BY kind, normalized ORDER BY builds DESC, name LIMIT :limit
                """
            ),
            {"limit": limit},
        )
        return tuple(UnofficialName(row.kind, row.name, row.builds) for row in rows)

    async def unofficial_holders(self, kind: UnofficialKind, name: str) -> Sequence[int]:
        rows = await self._active_session().scalars(
            sql_text(
                f"""
                WITH names AS ({_UNOFFICIAL_NAMES})
                SELECT DISTINCT build_id FROM names
                WHERE kind = :kind AND normalized = :normalized ORDER BY build_id
                """
            ),
            {"kind": kind, "normalized": normalize_tag_name(name)},
        )
        return tuple(rows)

    async def approved_tag(self, stable_key: str) -> TagDefinition | None:
        return await self._active_session().scalar(
            select(TagDefinition).where(
                TagDefinition.stable_key == stable_key,
                TagDefinition.moderation_status == TagModerationStatus.APPROVED,
                ~TagDefinition.withdrawn,
            )
        )

    async def get_access(self, build_ids: Sequence[int]) -> Sequence[BuildAccess]:
        """Return the visibility facts of the builds that exist, in ascending ID order."""
        return await load_build_access(
            self._active_session(), select(Build.id).where(Build.id.in_(build_ids)).order_by(Build.id)
        )


# One row per unofficial name on a build, with the name normalized the way `normalize_tag_name` does.
_UNOFFICIAL_NAMES = """
    SELECT b.id AS build_id, n.kind, n.name,
           lower(regexp_replace(n.name, '\\s+', ' ', 'g')) AS normalized
    FROM builds AS b
    CROSS JOIN LATERAL (
        SELECT 'restriction' AS kind, btrim(value #>> '{}') AS name
        FROM jsonb_path_query(b.extra_info, '$.unknown_restrictions.*[*]') AS v(value)
        UNION ALL
        SELECT 'pattern', btrim(value #>> '{}') FROM jsonb_path_query(b.extra_info, '$.unknown_patterns[*]') AS v(value)
        UNION ALL
        SELECT 'showcase', btrim(value #>> '{}') FROM jsonb_path_query(b.extra_info, '$.unknown_showcase_tags[*]') AS v(value)
    ) AS n
"""


async def load_build_access(session: AsyncSession, statement: Select[int]) -> Sequence[BuildAccess]:
    rows = await session.execute(statement.add_columns(Build.submission_status, Build.submitter_account_id))
    return tuple(BuildAccess(*row) for row in rows)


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
            opening = (
                select(Build.newest_timing_expression(entrances.normal_opening_time))
                .where(entrances.build_id == Build.id)
                .correlate(Build)
                .scalar_subquery()
            )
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
