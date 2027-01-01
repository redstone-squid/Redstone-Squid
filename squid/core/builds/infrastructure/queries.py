"""Read build catalogue projections and filtered listings."""

import asyncio
import uuid
from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from itertools import compress
from typing import Any, cast

from sqlalchemy import (
    ColumnElement,
    NotNullable,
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
from sqlalchemy.dialects.postgresql import aggregate_order_by
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import contains_eager, joinedload, load_only

from squid.core.accounts.infrastructure.attribution import attributed_credits, public_account_ids
from squid.core.accounts.models import Account, CreatorAlias
from squid.core.builds.application.durations import TICKS_PER_SECOND
from squid.core.builds.application.queries import (
    COLLABORATORS_SHOWN,
    BuildAccess,
    BuildListSort,
    BuildTagChoice,
    BuildTagChoices,
    CatalogueBuildRow,
    CreatorBuilds,
    CreatorChoice,
    CreatorCollaborator,
    CreatorYear,
    ListedBuild,
    MeasuredBuild,
    MeasuredBuilds,
    PublicBuildMention,
    PublicBuildPreview,
    PublicBuildSummary,
    iteration_measurements,
    measurement_fields,
)
from squid.core.builds.application.tag_review import UnofficialName
from squid.core.builds.domain import (
    ANY_DOOR_OPENING,
    DOOR_ORIENTATIONS,
    EMPTY_BUILD_FILTERS,
    EXTENDER_DIRECTIONS,
    FLIPPABLE_ORIENTATIONS,
    AttachmentKind,
    BuildListFilters,
    BuildStatus,
    Credit,
    CreditRole,
    OpeningChoice,
    RestrictionTypeLiteral,
    UnresolvedTags,
)
from squid.core.builds.domain.credits import NO_ONE_KINDS
from squid.core.builds.domain.door_form import DoorFormKind
from squid.core.builds.domain.door_openings import DoorMatch
from squid.core.builds.domain.models import BuildKind
from squid.core.builds.domain.opening_filter import DoorOpeningFilter
from squid.core.builds.domain.tags import UnresolvedTagKind, normalize_tag_name
from squid.core.builds.errors import InvalidBuildError
from squid.core.builds.infrastructure.listing import (
    at_chosen_opening,
    best_movement,
    count_opening_choices,
    filter_build_listing,
    is_trapdoor,
)
from squid.core.builds.infrastructure.loading import BuildLoader
from squid.core.builds.models import (
    BUILD_CLASS_BY_CATEGORY,
    Build,
    BuildCompatibleVersion,
    BuildCredit,
    BuildLink,
    BuildSourceMessage,
    BuildUnresolvedTag,
    Door,
    Entrance,
    Extender,
    FlyingMachine,
    FlyingMachineMode,
)
from squid.core.errors import DataIntegrityError
from squid.core.filters import SetMatchMode
from squid.core.messages.models import Message
from squid.core.pagination import FIRST_PAGE, Page, PageSelector
from squid.core.persistence.paging import KeysetOrder
from squid.core.schematics.domain.flight import Flight, MovementMode
from squid.core.search.domain import SearchRequest, SearchScope
from squid.core.search.infrastructure.repository import PostgresSearchBackend
from squid.core.search.models import SearchDocument, SearchDocumentContent
from squid.core.tags.domain import TagModerationStatus, TagSemanticKind
from squid.core.tags.infrastructure.loading import assignment_display_options
from squid.core.tags.models import (
    TagApplicability,
    TagAssignment,
    TagDefinition,
    TagRelation,
    TagSlug,
)
from squid.core.versions.domain import ReleaseCatalogue
from squid.core.versions.infrastructure.catalogue import ReleaseSnapshot
from squid.core.versions.models import Version


def _catalogue_listing() -> Select[*tuple[Any, ...]]:
    """One row per build, including the category fields that determine its title."""
    return (
        select(
            Build.id,
            Build.submission_status,
            Build.category,
            Build.width,
            Build.height,
            Build.depth,
            Build.display_name,
            Build.ai_generated,
            select(
                func.jsonb_agg(
                    aggregate_order_by(
                        func.jsonb_build_array(
                            BuildUnresolvedTag.kind, BuildUnresolvedTag.restriction_field, BuildUnresolvedTag.name
                        ),
                        BuildUnresolvedTag.position,
                    )
                )
            )
            .where(BuildUnresolvedTag.build_id == Build.id)
            .correlate(Build)
            .scalar_subquery()
            .label("unresolved"),
            Door.orientation.label("door_orientation"),
            Door.scaling.label("door_scaling"),
            Entrance.door_width,
            Entrance.door_height,
            Entrance.door_depth,
            Extender.orientation.label("extender_orientation"),
            Extender.extension_length,
            select(
                func.jsonb_agg(
                    func.jsonb_build_array(
                        FlyingMachineMode.dx, FlyingMachineMode.dy, FlyingMachineMode.dz, FlyingMachineMode.cycle_time
                    )
                )
            )
            .where(FlyingMachineMode.build_id == Build.id)
            .correlate(Build)
            .scalar_subquery()
            .label("flight_modes"),
        )
        .select_from(Build)
        .outerjoin(Entrance.__table__, Entrance.build_id == Build.id)
        .outerjoin(Door.__table__, Door.build_id == Build.id)
        .outerjoin(Extender.__table__, Extender.build_id == Build.id)
    )


def _catalogue_build(row: Mapping[str, Any], assignments: Sequence[TagAssignment], **fields: Any) -> Build:
    """Use the domain's title formatter for both the compact listing and full summaries."""
    try:
        category = BuildKind(row["category"])
        status = BuildStatus(row["submission_status"])
    except (TypeError, ValueError) as exc:
        msg = "A public build has invalid category or status metadata."
        raise DataIntegrityError(msg, context={"build_id": row.get("id")}) from exc

    fields.update(
        id=row["id"],
        submission_status=status,
        width=row["width"],
        height=row["height"],
        depth=row["depth"],
        tags=list(assignments),
        unresolved_tags=BuildUnresolvedTag.from_names(UnresolvedTags.from_entries(row["unresolved"] or ())),
        display_name=row["display_name"],
        ai_generated=row["ai_generated"],
    )
    if category in (BuildKind.DOOR, BuildKind.ENTRANCE):
        fields.update(door_width=row["door_width"], door_height=row["door_height"], door_depth=row["door_depth"])
    if category is BuildKind.DOOR:
        return Door(**fields, orientation=row["door_orientation"], scaling=row["door_scaling"])
    if category is BuildKind.EXTENDER:
        return Extender(**fields, orientation=row["extender_orientation"], extension_length=row["extension_length"])
    if category is BuildKind.FLYING_MACHINE:
        modes = (MovementMode((x, y, z), cycle_time) for x, y, z, cycle_time in row["flight_modes"] or ())
        return FlyingMachine(**fields, mode_rows=[FlyingMachineMode.from_mode(mode) for mode in modes])
    return BUILD_CLASS_BY_CATEGORY[category](**fields)


def _public_summary_from_selected_row(
    row: Mapping[str, Any],
    *,
    retained_preview: PublicBuildPreview | None = None,
    credits: Sequence[Credit],
    versions: Sequence[str],
    catalogue: ReleaseCatalogue,
    links: Sequence[BuildLink],
    assignments: Sequence[TagAssignment],
) -> PublicBuildSummary:
    """Map only the columns selected by the public-summary read model."""
    fields: dict[str, Any] = {
        "revision": row["revision"],
        "versions": list(versions),
        "version_spec_json": row["version_spec_json"],
        "unresolved_versions": row["unresolved_versions"],
        "timing_convention": row["timing_convention"],
        "dimensions_approximate": row["dimensions_approximate"],
        "reported_volume_approximate": row["reported_volume_approximate"],
        "reported_volume": row["reported_volume"],
        "credits": list(credits),
        "links": list(links),
        "submission_time": row["submission_time"],
        "edited_time": row["edited_time"],
    }
    if row["category"] in (BuildKind.DOOR, BuildKind.ENTRANCE):
        fields.update(
            normal_opening_time=row["normal_opening_time"],
            normal_closing_time=row["normal_closing_time"],
            normal_closing_time_approximate=row["normal_closing_time_approximate"],
            normal_opening_time_approximate=row["normal_opening_time_approximate"],
        )
    elif row["category"] == BuildKind.EXTENDER:
        fields["extender_type"] = row["extender_type"]
    build = _catalogue_build(row, assignments, **fields)
    build.retained_preview = retained_preview
    build.release_catalogue = catalogue
    try:
        return PublicBuildSummary.from_build(build, include_broader_tags=True)
    except InvalidBuildError as exc:
        msg = "A public build cannot be rendered from its persisted category metadata."
        raise DataIntegrityError(msg, context={"build_id": row["id"]}) from exc


class PostgresBuildQueries:
    __slots__ = ("_active_session", "_loader", "_search")

    def __init__(self, active_session: Callable[[], AsyncSession], *, media_base_url: str | None = None) -> None:
        self._active_session = active_session
        self._loader = BuildLoader(media_base_url)
        self._search = PostgresSearchBackend(active_session)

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
            keys = await self._search.matching_keys(_search_request(filters, statuses))
            statement = statement.where(Build.id.cast(String).in_(keys))
        return filter_build_listing(
            statement, statuses=statuses, submitter_account_id=submitter_account_id, filters=filters
        )

    async def _order(
        self, sort: BuildListSort, *, statuses: frozenset[BuildStatus], filters: BuildListFilters
    ) -> KeysetOrder:
        """Return the keyset order a build listing displays in."""
        if sort is not BuildListSort.RELEVANCE:
            return _build_order(sort, filters)
        score = await self._search.match_score(_search_request(filters, statuses)) if filters.query else None
        if score is None:
            return _build_order(sort, filters)
        matched = (
            select(score)
            .where(SearchDocument.resource_kind == "build", SearchDocument.source_key == Build.id.cast(String))
            .correlate(Build)
            .scalar_subquery()
        )
        return KeysetOrder(sort, matched, Build.id, descending=True)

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
            same_opening = (
                select(Entrance.build_id)
                .select_from(Entrance.__table__)
                .where(
                    Entrance.build_id == Build.id,
                    Entrance.door_width == source.door_width,
                    Entrance.door_height == source.door_height,
                    func.coalesce(Entrance.door_depth, 1) == (source.door_depth or 1),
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

    async def measured(self, filters: BuildListFilters) -> MeasuredBuilds:
        filters = await self._with_door_families(filters)
        families = filters.door_families or ()
        chosen = {family.build_id: family.chosen for family in families}
        time = case(
            (
                Entrance.build_id.is_not(None) & ~Entrance.normal_opening_time_approximate,
                Build.newest_timing_expression(
                    at_chosen_opening(Entrance.normal_opening_time, "opening_time", families)
                ),
            ),
            (Extender.build_id.is_not(None) & ~Extender.retraction_time_approximate, Extender.retraction_time),
        )
        if filters.flight is not None:
            time = TICKS_PER_SECOND / best_movement("speed", filters.flight, filters.measurements)
        rows = await self._active_session().execute(
            await self._listing(
                _catalogue_listing()
                .add_columns(
                    Build.reported_volume,
                    Build.reported_volume_approximate,
                    Build.dimensions_approximate,
                    time.label("time"),
                )
                .where(Build.record_eligible),
                statuses=frozenset({BuildStatus.APPROVED}),
                submitter_account_id=None,
                filters=filters,
            )
        )
        competing = rows.mappings().all()
        timed = [row for row in competing if row["time"] is not None]
        assignments = await self._catalogue_tags([row["id"] for row in timed], titles_only=True)
        builds = []
        for row in timed:
            build = _catalogue_build(
                cast(Mapping[str, Any], row),
                assignments[row["id"]],
                reported_volume=row["reported_volume"],
                reported_volume_approximate=row["reported_volume_approximate"],
                dimensions_approximate=row["dimensions_approximate"],
            )
            size = build.pictured_size
            volume, approximate = size.volume
            exact = not approximate and not size.volume_conflict
            if (at := chosen.get(build.id)) is not None:
                volume, exact = at.volume, True
            if volume is not None and exact:
                named = CatalogueBuildRow.from_build(build)
                builds.append(
                    MeasuredBuild(build.id, named.given_name or named.catalogue_name.inline, volume, row["time"])
                )
        return MeasuredBuilds(tuple(builds), len(competing) - len(builds))

    async def _with_door_families(self, filters: BuildListFilters) -> BuildListFilters:
        """`filters` with the expandable and tileable doors its opening keeps."""
        if filters.door_opening.is_any or filters.door_families is not None:
            return filters
        result = await self._active_session().execute(
            select(Door.id, Door.orientation, NotNullable(Door.scaling)).where(Door.scaling.is_not(None))
        )
        rows = result.all()
        tiles = await self._asks_for_tiles(filters)

        def matching() -> tuple[DoorMatch, ...]:
            families = (
                DoorMatch.match(
                    build_id,
                    scaling,
                    filters.door_opening,
                    flippable=orientation in FLIPPABLE_ORIENTATIONS,
                    tiles=tiles,
                )
                for build_id, orientation, scaling in rows
            )
            return tuple(family for family in families if family is not None)

        # The first look at every door's formulas can take a second.
        return replace(filters, door_families=await asyncio.to_thread(matching))

    async def _asks_for_tiles(self, filters: BuildListFilters) -> bool:
        keys = await self._active_session().scalars(
            select(TagDefinition.stable_key)
            .join(TagSlug, TagSlug.tag_id == TagDefinition.id)
            .where(TagSlug.slug.in_(filters.restriction_slugs))
        )
        return any(DoorFormKind.from_tag(key) is DoorFormKind.TILEABLE for key in keys)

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
        columns = {column.key: column for model in (Build, Entrance, Extender) for column in model.__table__.c}
        names = dict.fromkeys(name for category in BuildKind for name in measurement_fields(category))
        row = (
            (
                await self._active_session().execute(
                    select(Build.category, *(columns[name].label(name) for name in names))
                    .select_from(Build)
                    .outerjoin(Entrance.__table__, Entrance.build_id == Build.id)
                    .outerjoin(Extender.__table__, Extender.build_id == Build.id)
                    .where(Build.id == build_id, Build.submission_status == BuildStatus.APPROVED)
                )
            )
            .mappings()
            .one_or_none()
        )
        return None if row is None else iteration_measurements(BuildKind(row["category"]), cast(Mapping[str, Any], row))

    async def approved_successors(self, build_id: int) -> Sequence[int]:
        return (
            await self._active_session().scalars(
                select(Build.id)
                .where(Build.predecessor_id == build_id, Build.submission_status == BuildStatus.APPROVED)
                .order_by(Build.id)
            )
        ).all()

    async def get_public_mentions(self, build_ids: Sequence[int]) -> Sequence[PublicBuildMention]:
        by_id = await self._summaries(build_ids, approved_only=True)
        return tuple(PublicBuildMention.from_summary(by_id[id].summary) for id in build_ids if id in by_id)

    async def _catalogue_tags(self, build_ids: Sequence[int], *, titles_only: bool) -> dict[int, list[TagAssignment]]:
        """List each build's tags in order, loading units and values only for summaries."""
        statement = select(TagAssignment).join(TagAssignment.definition).where(TagAssignment.build_id.in_(build_ids))
        if titles_only:
            statement = statement.options(
                load_only(TagAssignment.tag_id, TagAssignment.display_order, raiseload=True),
                contains_eager(TagAssignment.definition)
                .load_only(
                    TagDefinition.stable_key,
                    TagDefinition.display_name,
                    TagDefinition.normalized_name,
                    TagDefinition.title_rank,
                    TagDefinition.semantic_kind,
                    TagDefinition.pattern_group,
                    TagDefinition.restriction_type,
                    raiseload=True,
                )
                .joinedload(TagDefinition.translations),
            )
        else:
            statement = statement.options(*assignment_display_options())
        assignments: dict[int, list[TagAssignment]] = defaultdict(list)
        for tag in (await self._active_session().scalars(statement)).unique():
            assignments[tag.build_id].append(tag)
        for tags in assignments.values():
            tags.sort(key=lambda tag: tag.listing_key)
        return assignments

    async def _summaries(self, build_ids: Sequence[int], *, approved_only: bool) -> dict[int, ListedBuild]:
        if not build_ids:
            return {}
        session = self._active_session()
        rows = (
            (
                await session.execute(
                    _catalogue_listing()
                    .add_columns(
                        Build.revision,
                        Build.submitter_account_id,
                        Build.dimensions_approximate,
                        Build.reported_volume_approximate,
                        Build.reported_volume,
                        Build.version_spec_json.label("version_spec_json"),
                        Build.unresolved_versions,
                        Build.timing_convention,
                        Build.submission_time,
                        Build.edited_time,
                        Entrance.normal_opening_time,
                        Entrance.normal_closing_time,
                        Entrance.normal_closing_time_approximate,
                        Entrance.normal_opening_time_approximate,
                        Extender.extender_type,
                    )
                    .where(
                        Build.id.in_(build_ids),
                        Build.submission_status == BuildStatus.APPROVED if approved_only else true(),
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
            .where(BuildLink.build_id.in_(found_ids), BuildLink.media_type.in_(("render", "image", "video")))
            .order_by(BuildLink.build_id, BuildLink.url)
        ):
            links[link.build_id].append(link)

        assignments = await self._catalogue_tags(found_ids, titles_only=False)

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
        filters = await self._with_door_families(filters)
        listing = await self._listing(
            select(Build), statuses=statuses, submitter_account_id=submitter_account_id, filters=filters
        )
        order = await self._order(sort, statuses=statuses, filters=filters)
        page = await order.page(
            session,
            listing.options(*BuildLoader.load_options()),
            selector,
            page_size=page_size,
        )
        return page.with_items(await self._loader.load_many(session, list(page.items)))

    async def list_catalogue_rows(
        self,
        *,
        statuses: frozenset[BuildStatus],
        filters: BuildListFilters = EMPTY_BUILD_FILTERS,
        sort: BuildListSort = BuildListSort.ID,
        selector: PageSelector,
        page_size: int,
    ) -> Page[CatalogueBuildRow]:
        """Load the fields used by the title formatter without hydrating a full summary."""
        session = self._active_session()
        filters = await self._with_door_families(filters)
        listing = await self._listing(select(Build.id), statuses=statuses, submitter_account_id=None, filters=filters)
        order = await self._order(sort, statuses=statuses, filters=filters)
        page = await order.page(
            session,
            listing,
            selector,
            page_size=page_size,
        )
        if not page.items:
            return page.with_items(())
        result = await session.execute(_catalogue_listing().where(Build.id.in_(page.items)))
        rows = {row["id"]: cast(Mapping[str, Any], row) for row in result.mappings()}
        assignments = await self._catalogue_tags(list(rows), titles_only=True)
        return page.with_items(
            CatalogueBuildRow.from_build(_catalogue_build(rows[id], assignments[id])) for id in page.items if id in rows
        )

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
        """Summarize the page `list_page` would load, with expandable doors also measured at the filter's one opening."""
        filters = await self._with_door_families(filters)
        listing = await self._listing(
            select(Build.id), statuses=statuses, submitter_account_id=submitter_account_id, filters=filters
        )
        order = await self._order(sort, statuses=statuses, filters=filters)
        page = await order.page(
            self._active_session(),
            listing,
            selector,
            page_size=page_size,
        )
        by_id = await self._summaries(page.items, approved_only=False)
        # A build deleted since the page query is left out.
        chosen = {family.build_id: family.chosen for family in filters.door_families or ()}
        return page.with_items(by_id[id].summary.at_opening(chosen.get(id)) for id in page.items if id in by_id)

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
            ).all()
        )
        slug_kinds = dict(
            (
                await session.execute(
                    select(TagSlug.slug, TagDefinition.semantic_kind)
                    .join(TagDefinition, TagDefinition.id == TagSlug.tag_id)
                    .where(TagSlug.slug.in_(filters.tag_slugs))
                )
            ).all()
        )
        scope = await self._listing(
            select(Build.id),
            statuses=statuses,
            submitter_account_id=submitter_account_id,
            filters=BuildListFilters(query=filters.query, lenient_query=filters.lenient_query),
        )
        filters = replace(await self._with_door_families(filters), query="")
        if not filters.pattern_slugs and filters.pattern_match is SetMatchMode.ANY:
            # The same builds as ALL, which is what widening gives, so the menus can share one query.
            filters = replace(filters, pattern_match=SetMatchMode.ALL)

        def candidates(selection: BuildListFilters) -> Select[int]:
            return filter_build_listing(
                scope, statuses=statuses, submitter_account_id=submitter_account_id, filters=selection
            )

        patterns, pattern_match = filters.pattern_match.widened(filters.pattern_slugs)
        restrictions, restriction_match = filters.restriction_match.widened(filters.restriction_slugs)
        counts: dict[BuildListFilters, dict[int, int]] = {}
        options = {}
        applicable = (
            set(
                await session.scalars(
                    select(TagApplicability.tag_id).where(TagApplicability.build_kind.in_(filters.categories))
                )
            )
            if filters.categories
            else {tag.id for tag in definitions}
        )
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
            if others not in counts:
                # Selecting a parent also lists builds tagged with any descendant.
                lineage = select(TagDefinition.id.label("tag_id"), TagDefinition.id.label("ancestor_id")).cte(
                    recursive=True
                )
                lineage = lineage.union(
                    select(lineage.c.tag_id, TagRelation.target_tag_id)
                    .join(lineage, TagRelation.source_tag_id == lineage.c.ancestor_id)
                    .where(TagRelation.relation_kind == "is_a")
                )
                rows = await session.execute(
                    select(lineage.c.ancestor_id, func.count(TagAssignment.build_id.distinct()))
                    .join(TagAssignment, TagAssignment.tag_id == lineage.c.tag_id)
                    .where(TagAssignment.build_id.in_(candidates(others)))
                    .group_by(lineage.c.ancestor_id)
                )
                counts[others] = dict(rows.all())
            options[kind] = tuple(
                BuildTagChoice(
                    tag.slug,
                    tag.display_name,
                    cast(RestrictionTypeLiteral | None, tag.restriction_type),
                    counts[others].get(tag.id, 0),
                    tag.pattern_group,
                )
                for tag in definitions
                if tag.semantic_kind == kind
                and (
                    kind == TagSemanticKind.SHOWCASE
                    or tag.id in applicable
                    or tag.id in counts[others]
                    or tag.slug in (*filters.pattern_slugs, *filters.restriction_slugs)
                )
            )
        creator_builds = candidates(replace(filters, creator_name_ids=(), unattributed=False))
        credited = select(BuildCredit.alias_id).where(BuildCredit.build_id.in_(creator_builds))
        creators = await self._creator_choices(CreatorAlias.id.in_(filters.creator_name_ids))
        door_types: set[str] = set()
        for orientation, trapdoor in await session.execute(
            select(NotNullable(Door.orientation), is_trapdoor())
            .select_from(Door.__table__)
            .distinct()
            .where(Door.build_id.in_(candidates(replace(filters, door_orientations=()))))
        ):
            door_types |= {orientation, "Trapdoor"} if trapdoor else {orientation}
        directions = set(
            await session.scalars(
                select(Extender.orientation)
                .select_from(Extender.__table__)
                .distinct()
                .where(Extender.build_id.in_(candidates(replace(filters, extender_directions=()))))
            )
        )
        # Only a listing of one of these kinds offers their own filters.
        any_length = tuple(bounds for bounds in filters.measurements if bounds[0] != "length")
        lengths = (
            await session.scalars(
                select(NotNullable(Extender.extension_length))
                .select_from(Extender.__table__)
                .distinct()
                .where(
                    Extender.extension_length.is_not(None),
                    Extender.build_id.in_(candidates(replace(filters, measurements=any_length))),
                )
            )
            if BuildKind.EXTENDER in filters.categories
            else ()
        )
        flights = (
            (
                await session.execute(
                    select(*(candidates(replace(filters, flight=flight)).exists() for flight in Flight))
                )
            ).one()
            if BuildKind.FLYING_MACHINE in filters.categories
            else ()
        )
        attachments = [
            kind
            for kind in AttachmentKind
            if await session.scalar(
                select(candidates(replace(filters, attachments=(*filters.attachments, kind))).exists())
            )
        ]
        return BuildTagChoices(
            options[TagSemanticKind.PATTERN],
            options[TagSemanticKind.RESTRICTION],
            options[TagSemanticKind.SHOWCASE],
            creators,
            bool(await session.scalar(select(credited.exists()))),
            tuple(door_type for door_type in DOOR_ORIENTATIONS if door_type in door_types),
            tuple(direction for direction in EXTENDER_DIRECTIONS if direction in directions),
            tuple(sorted(lengths)),
            tuple(compress(Flight, flights)),
            tuple(attachments),
        )

    async def opening_choices(self, filters: BuildListFilters) -> tuple[OpeningChoice, ...]:
        """The suggested openings among the approved builds `filters` lists, whatever their opening."""
        rows = await self._listing(
            select(
                Entrance.door_width.label("width"),
                Entrance.door_height.label("height"),
                func.coalesce(Entrance.door_depth, 1).label("depth"),
                func.coalesce(Door.orientation.in_(FLIPPABLE_ORIENTATIONS), false()).label("flippable"),
                Build.id.label("build_id"),
            )
            .select_from(Build)
            .join(Entrance.__table__, Entrance.build_id == Build.id)
            .outerjoin(Door.__table__, Door.build_id == Build.id),
            statuses=frozenset({BuildStatus.APPROVED}),
            submitter_account_id=None,
            filters=replace(filters, door_opening=ANY_DOOR_OPENING),
        )
        listed = rows.subquery()
        doors = (
            await self._active_session().execute(
                select(Door.id, NotNullable(Door.scaling), listed.c.flippable)
                .join(listed, listed.c.build_id == Door.id)
                .where(Door.scaling.is_not(None))
            )
        ).all()
        tiles = await self._asks_for_tiles(filters)

        def families(openings: Sequence[DoorOpeningFilter]) -> list[int]:
            return [
                sum(
                    DoorMatch.match(build_id, scaling, opening, flippable=flippable, tiles=tiles) is not None
                    for build_id, scaling, flippable in doors
                )
                for opening in openings
            ]

        return await count_opening_choices(self._active_session(), listed, families)

    async def creator_choices(self, filters: BuildListFilters) -> tuple[CreatorChoice, ...]:
        """The creators credited on the approved builds `filters` lists, by name."""
        builds = await self._listing(
            select(Build.id),
            statuses=frozenset({BuildStatus.APPROVED}),
            submitter_account_id=None,
            filters=filters,
        )
        return await self._creator_choices(
            CreatorAlias.id.in_(select(BuildCredit.alias_id).where(BuildCredit.build_id.in_(builds)))
        )

    async def _creator_choices(self, matching: ColumnElement[bool]) -> tuple[CreatorChoice, ...]:
        rows = await self._active_session().execute(
            select(CreatorAlias.id, CreatorAlias.name)
            .where(matching)
            .order_by(CreatorAlias.normalized_name, CreatorAlias.id)
        )
        return tuple(CreatorChoice(str(id), name) for id, name in rows)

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

        A person is their public account, else their provider ID, else their alias, so one
        person credited under several names counts once. Credits to no one are not people.
        Credits matching the listing's own account or name filter are the subject, not
        collaborators. Each person shows the name printed on their newest shared build.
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
            if public_id in subjects or credit.alias_id in filters.creator_name_ids or credit.kind in NO_ONE_KINDS:
                continue
            person = public_id or ((credit.kind, credit.subject) if credit.subject else credit.alias_id)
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
        under several names or identities counts once. Other credits count by provider
        subject, then alias. Credits to no one are not counted.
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
            BuildCredit.kind.cast(String) + ":" + BuildCredit.subject,
            "alias:" + BuildCredit.alias_id.cast(String),
        )
        statement = (
            select(func.count(func.distinct(person)))
            .select_from(BuildCredit)
            .join(Build, Build.id == BuildCredit.build_id)
            .where(
                Build.submission_status == BuildStatus.APPROVED,
                BuildCredit.role.in_((CreditRole.CREATOR, CreditRole.DESIGNER)),
                BuildCredit.kind.not_in(NO_ONE_KINDS),
            )
        )
        return await self._active_session().scalar(statement) or 0

    async def unofficial_names(self) -> Sequence[UnofficialName]:
        rows = await self._active_session().execute(
            sql_text("""
                SELECT kind, mode() WITHIN GROUP (ORDER BY name) AS name, count(*) AS builds,
                       (array_agg(build_id ORDER BY build_id DESC))[1:3] AS examples
                FROM build_unresolved_tags GROUP BY kind, normalized_name ORDER BY builds DESC, name
            """)
        )
        return tuple(UnofficialName(row.kind, row.name, row.builds, tuple(row.examples)) for row in rows)

    async def unofficial_holders(self, kind: UnresolvedTagKind, name: str) -> Sequence[int]:
        rows = await self._active_session().scalars(
            select(BuildUnresolvedTag.build_id)
            .where(BuildUnresolvedTag.kind == kind, BuildUnresolvedTag.normalized_name == normalize_tag_name(name))
            .order_by(BuildUnresolvedTag.build_id)
        )
        return tuple(rows)

    async def posts(self, build_ids: Sequence[int]) -> dict[int, str]:
        rows = await self._active_session().execute(
            select(
                BuildSourceMessage.build_id,
                func.string_agg(Message.content, aggregate_order_by(literal("\n"), Message.id)),
            )
            .join(Message, Message.id == BuildSourceMessage.message_id)
            .where(
                BuildSourceMessage.build_id.in_(build_ids), Message.deleted_at.is_(None), Message.content.is_not(None)
            )
            .group_by(BuildSourceMessage.build_id)
        )
        return {build_id: text for build_id, text in rows}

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


async def load_build_access(session: AsyncSession, statement: Select[int]) -> Sequence[BuildAccess]:
    rows = await session.execute(statement.add_columns(Build.submission_status, Build.submitter_account_id))
    return tuple(BuildAccess(*row) for row in rows)


def _search_request(filters: BuildListFilters, statuses: frozenset[BuildStatus]) -> SearchRequest:
    return SearchRequest(
        filters.query,
        scope=SearchScope.BUILDS,
        visible_statuses=frozenset(status.name.lower() for status in statuses),
        lenient=filters.lenient_query,
    )


def _build_order(sort: BuildListSort, filters: BuildListFilters) -> KeysetOrder:
    """Return the order of a sort, which for relevance is the one used without search text.

    Volume and time compare doors of more than one size at the listing's one opening. Without one
    they have neither, so they come last.
    """
    families = filters.door_families or ()
    match sort:
        case BuildListSort.ID:
            return KeysetOrder(sort, Build.id, Build.id, descending=True)
        case BuildListSort.NEWEST | BuildListSort.RELEVANCE:
            return KeysetOrder(BuildListSort.NEWEST, Build.submission_time, Build.id, descending=True)
        case BuildListSort.OLDEST:
            return KeysetOrder(sort, Build.submission_time, Build.id, descending=False)
        case BuildListSort.UPDATED:
            return KeysetOrder(sort, Build.edited_time, Build.id, descending=True)
        case BuildListSort.FASTEST_OPEN | BuildListSort.FASTEST_CLOSE:
            column, name = (
                (Entrance.normal_opening_time, "opening_time")
                if sort is BuildListSort.FASTEST_OPEN
                else (Entrance.normal_closing_time, "closing_time")
            )
            ticks = (
                select(Build.newest_timing_expression(at_chosen_opening(column, name, families)))
                .select_from(Entrance.__table__)
                .where(Entrance.build_id == Build.id)
                .correlate(Build)
                .scalar_subquery()
            )
            return KeysetOrder(sort, ticks, Build.id, descending=False)
        case BuildListSort.LONGEST_EXTENSION | BuildListSort.FASTEST_EXTENSION:
            longest = sort is BuildListSort.LONGEST_EXTENSION
            extension = (
                select(Extender.extension_length if longest else Extender.extension_time)
                .select_from(Extender.__table__)
                .where(Extender.build_id == Build.id)
                .correlate(Build)
                .scalar_subquery()
            )
            return KeysetOrder(sort, extension, Build.id, descending=longest)
        case BuildListSort.FASTEST_FLIGHT:
            speed = best_movement("speed", filters.flight, filters.measurements)
            return KeysetOrder(sort, speed, Build.id, descending=True)
        case BuildListSort.SMALLEST_PINHOLE:
            pinhole = best_movement("pinhole_size", filters.flight, filters.measurements)
            return KeysetOrder(sort, pinhole, Build.id, descending=False)
        case BuildListSort.FEWEST_PISTONS:
            pistons = (
                select(FlyingMachine.piston_count)
                .select_from(FlyingMachine.__table__)
                .where(FlyingMachine.build_id == Build.id)
                .correlate(Build)
                .scalar_subquery()
            )
            return KeysetOrder(sort, pistons, Build.id, descending=False)
        case BuildListSort.SMALLEST_VOLUME:
            volume = at_chosen_opening(Build.catalogue_volume_order(), "volume", families)
            return KeysetOrder(sort, volume, Build.id, descending=False)
        case BuildListSort.TITLE:
            indexed = (
                select(SearchDocumentContent.title)
                .join(SearchDocument, SearchDocument.id == SearchDocumentContent.document_id)
                .where(SearchDocument.resource_kind == "build", SearchDocument.source_key == Build.id.cast(String))
                .scalar_subquery()
            )
            return KeysetOrder(
                sort, func.lower(func.coalesce(Build.display_name, indexed), type_=String), Build.id, descending=False
            )
