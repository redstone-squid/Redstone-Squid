"""Read approved builds and project them into record candidates."""

from collections import defaultdict
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import replace

from sqlalchemy import (
    ColumnElement,
    NotNullable,
    Select,
    and_,
    exists,
    func,
    or_,
    select,
    text,
    tuple_,
)
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import defer, selectinload

from squid.core.builds.domain import BuildStatus
from squid.core.builds.domain.door_form import DoorFormKind, ExpandableDoor, FixedDoor, TileableDoor
from squid.core.builds.domain.expansion import ExpansionFormulas
from squid.core.builds.domain.expansion_evaluation import NormalizedExpansion
from squid.core.builds.domain.measurements import BuildSize, EntranceSpec
from squid.core.builds.domain.models import BuildKind
from squid.core.builds.domain.openings import Opening
from squid.core.builds.domain.timing import TimingConvention
from squid.core.builds.models import (
    Build,
    BuildCompatibleVersion,
    BuildUnresolvedTag,
    Door,
    Entrance,
    Extender,
    FlyingMachine,
    Utility,
)
from squid.core.catalogue.domain import TitleTerm
from squid.core.records.application.candidates import CandidateBuild, CandidateTag
from squid.core.records.domain import Candidate, DoorCategory, ExtenderCategory, TimingVariant
from squid.core.records.models import RecordTagRole
from squid.core.schematics.domain.flight import Flight
from squid.core.tags.domain.official import Expansion
from squid.core.tags.infrastructure.loading import assignment_display_options, definition_display_options
from squid.core.tags.models import TagAssignment, TagDefinition, TagSlug, display_conversion_scale
from squid.core.tags.official import OFFICIAL_TAGS
from squid.core.versions.domain import Edition
from squid.core.versions.models import Version


class PostgresRecordCandidateRepository:
    def __init__(self, active_session: Callable[[], AsyncSession]) -> None:
        self._active_session = active_session

    async def begin_computation(self) -> None:
        await self._active_session().execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ"))

    async def list_confirmed(self, kind: BuildKind) -> Sequence[CandidateBuild]:
        """Load the approved candidates of one kind."""
        session = self._active_session()
        if kind is BuildKind.DOOR:
            statement = select(Door).where(
                or_(
                    Door.scaling.is_not(None),
                    and_(Door.door_width.is_not(None), Door.door_height.is_not(None)),
                ),
            )
            return await self._list_doors(session, statement)
        return await self._list_others(session, kind)

    async def list_door_competitors(self, door: CandidateBuild) -> Sequence[CandidateBuild]:
        """Load the approved doors that can share a category with `door`, which must have a fixed opening.

        Restrictions with values also need the limits set by doors of other sizes, which are not loaded.
        """
        assert door.door is not None and door.door_opening is not None
        width, height, depth = door.door_opening
        statement = select(Door).where(
            or_(
                Door.scaling.is_not(None),
                and_(
                    Door.door_width == width,
                    Door.door_height == height,
                    func.coalesce(Door.door_depth, 1) == depth,
                ),
            ),
            Door.orientation == door.door.orientation,
            # Patterns of a single edition are left out of the other edition's categories.
            *(Door.tags.any(TagAssignment.tag_id == tag.id) for tag in door.types if tag.edition is None),
        )
        return tuple(
            candidate
            for candidate in await self._list_doors(self._active_session(), statement)
            if candidate.door_opening in (None, door.door_opening)
        )

    async def get(self, build_id: int) -> CandidateBuild | None:
        session = self._active_session()
        kind = await session.scalar(select(Build.category).where(Build.id == build_id))
        if kind is None or kind is BuildKind.OTHER:
            return None
        if kind is BuildKind.DOOR:
            found = await self._list_doors(session, select(Door).where(Door.id == build_id))
        else:
            found = await self._list_others(session, kind, Build.id == build_id)
        return next(iter(found), None)

    async def list_for_door_opening(
        self, opening: Opening, orientation: str, version_id: int | None = None, *, edition: Edition = "Java"
    ) -> Sequence[CandidateBuild]:
        """Read fixed doors at `opening` and every door with formulas."""
        width, height, depth = opening
        fixed_domain = and_(
            Door.door_width == width,
            Door.door_height == height,
            func.coalesce(Door.door_depth, 1) == depth,
        )
        versions: tuple[ColumnElement[bool], ...] = ()
        if version_id is not None:
            versions = (
                Door.compatible_versions.any(version_id=version_id),
                select(Version.id).where(Version.id == version_id, Version.edition == edition).exists(),
            )
        return tuple(
            candidate
            for candidate in await self._families_and(fixed_domain, Door.orientation == orientation, *versions)
            if candidate.door_opening in (None, opening)
        )

    async def list_for_door_openings(
        self,
        openings: Collection[Opening],
        orientations: Collection[str],
        *,
        edition: Edition,
        pattern_slugs: Collection[str] = (),
    ) -> Sequence[CandidateBuild]:
        """Read fixed doors at any of `openings` and all potentially matching families."""
        fixed_domain = tuple_(Door.door_width, Door.door_height, func.coalesce(Door.door_depth, 1)).in_(openings)
        patterns = (
            Door.tags.any(TagAssignment.tag_id.in_(select(TagSlug.tag_id).where(TagSlug.slug == slug)))
            for slug in pattern_slugs
        )
        return tuple(
            candidate
            for candidate in await self._families_and(fixed_domain, Door.orientation.in_(orientations), *patterns)
            if edition in candidate.editions and (candidate.door_opening is None or candidate.door_opening in openings)
        )

    async def door_formulas(self, build_ids: Collection[int]) -> dict[int, ExpansionFormulas]:
        rows = await self._active_session().execute(
            select(Door.id, NotNullable(Door.scaling)).where(Door.id.in_(build_ids), Door.scaling.is_not(None))
        )
        return {
            build_id: scaling.formulas
            for build_id, scaling in rows
            if isinstance(scaling, ExpandableDoor) and scaling.formulas is not None
        }

    async def tags(self, slugs: Collection[str]) -> dict[str, CandidateTag]:
        rows = await self._active_session().execute(
            select(TagSlug.slug, TagDefinition)
            .join(TagDefinition, TagDefinition.id == TagSlug.tag_id)
            .where(TagSlug.slug.in_(slugs))
            .options(*definition_display_options())
        )
        return {
            slug: _candidate_tag(definition, role)
            for slug, definition in rows
            for role in (RecordTagRole.PATTERN, RecordTagRole.RESTRICTION)
            if _is_record_tag(definition, role)
        }

    async def trapdoor(self) -> CandidateTag | None:
        definition = await self._active_session().scalar(
            select(TagDefinition)
            .where(TagDefinition.stable_key == OFFICIAL_TAGS.trapdoor.key)
            .options(*definition_display_options())
        )
        return _candidate_tag(definition, RecordTagRole.RESTRICTION) if definition is not None else None

    async def _families_and(
        self, fixed: ColumnElement[bool], *conditions: ColumnElement[bool]
    ) -> Sequence[CandidateBuild]:
        """Read the doors under `conditions` that scale or match `fixed`. Call first in a unit of work.

        The columns of an expandable door without formulas can't place its example's opening, so
        callers check the opening of each result that has one.
        """
        session = self._active_session()
        # Related facts use separate SELECTs, so pin their view before reading.
        await session.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
        statement = select(Door).where(or_(Door.scaling.is_not(None), fixed), *conditions).order_by(Door.id)
        return await self._list_doors(session, statement)

    async def bedrock_version_ids(self) -> frozenset[int]:
        return frozenset(await self._active_session().scalars(select(Version.id).where(Version.edition == "Bedrock")))

    async def _list_doors(self, session: AsyncSession, statement: Select[Door]) -> Sequence[CandidateBuild]:
        statement = statement.where(_competes(Door)).options(
            defer(Door.embedding), selectinload(Door.tags).options(*assignment_display_options())
        )
        doors = tuple((await session.execute(statement)).unique().scalars())
        expansion_tags = await self._restriction_definitions(session)
        versions = await self._version_ids(tuple(door.id for door in doors))
        candidates = (
            door_candidate(door, versions=versions.get(door.id, frozenset()), expansion_tags=expansion_tags)
            for door in doors
        )
        return tuple(candidate for candidate in candidates if candidate is not None)

    async def _restriction_definitions(self, session: AsyncSession) -> dict[str, TagDefinition]:
        statement = (
            select(TagDefinition)
            .where(
                TagDefinition.semantic_kind == "restriction",
                TagDefinition.stable_key.is_not(None),
                ~TagDefinition.withdrawn,
            )
            .options(*definition_display_options())
        )
        return {tag.stable_key: tag for tag in await session.scalars(statement) if _is_record_tag(tag, "restriction")}

    async def _list_others(
        self, session: AsyncSession, kind: BuildKind, *conditions: ColumnElement[bool]
    ) -> Sequence[CandidateBuild]:
        """Load the approved candidates of a kind other than door."""
        models: dict[BuildKind, type[Build]] = {
            BuildKind.ENTRANCE: Entrance,
            BuildKind.EXTENDER: Extender,
            BuildKind.FLYING_MACHINE: FlyingMachine,
            BuildKind.UTILITY: Utility,
        }
        model = models[kind]
        statement = (
            select(model)
            # The entrances table also holds each door's timing and opening facts.
            .where(_competes(model), model.category == kind, *conditions)
            .options(defer(model.embedding), selectinload(model.tags).options(*assignment_display_options()))
        )
        if kind is BuildKind.FLYING_MACHINE:
            statement = statement.options(selectinload(FlyingMachine.mode_rows))
        builds = tuple((await session.scalars(statement)).unique())
        definitions = await self._restriction_definitions(session)
        versions = await self._version_ids(tuple(build.id for build in builds))
        candidates = (
            candidate_of(build, versions=versions.get(build.id, frozenset()), definitions=definitions)
            for build in builds
        )
        return tuple(candidate for candidate in candidates if candidate is not None)

    async def _version_ids(self, build_ids: tuple[int, ...]) -> dict[int, frozenset[int]]:
        # Plain rows: ORM objects for every compatible version cost seconds across the catalogue.
        rows = await self._active_session().execute(
            select(BuildCompatibleVersion.build_id, BuildCompatibleVersion.version_id).where(
                BuildCompatibleVersion.build_id.in_(build_ids)
            )
        )
        grouped: dict[int, set[int]] = defaultdict(set)
        for build_id, version_id in rows:
            grouped[build_id].add(version_id)
        return {build_id: frozenset(ids) for build_id, ids in grouped.items()}


def _editions(build: Build) -> frozenset[Edition]:
    return frozenset(build.version_spec.editions)


def _with_tile_volume(candidate: Candidate, size: BuildSize) -> Candidate:
    volume, approximate = size.tile_volume
    return replace(candidate, fixed_volume=None if approximate else volume)


def _with_volume(candidate: Candidate, size: BuildSize) -> Candidate:
    volume, approximate = size.volume
    if size.volume_conflict:
        return candidate
    if volume is not None and not approximate:
        return replace(candidate, fixed_volume=volume)
    if not size.dimensions_approximate:
        return candidate.with_dimensions(*size.dimensions)
    return candidate


def _competes(model: type[Build]) -> ColumnElement[bool]:
    """Only approved, eligible builds with resolved patterns compete."""
    return and_(
        model.submission_status == BuildStatus.APPROVED,
        ~exists().where(BuildUnresolvedTag.build_id == model.id, BuildUnresolvedTag.kind == "pattern"),
        model.record_eligible,
    )


def _entrance_timing(door: EntranceSpec, convention: TimingConvention | None) -> TimingVariant:
    return TimingVariant(
        TimingConvention.newest_door_timings(
            (
                None if door.normal_opening_time_approximate else door.normal_opening_time,
                None if door.visible_opening_time_approximate else door.visible_opening_time,
                None if door.normal_closing_time_approximate else door.normal_closing_time,
                None if door.visible_closing_time_approximate else door.visible_closing_time,
                None if door.opening_reset_time_approximate else door.opening_reset_time,
                None if door.closing_reset_time_approximate else door.closing_reset_time,
            ),
            convention,
        )
    )


def pattern_candidate(
    build: Entrance | Utility,
    *,
    versions: frozenset[int],
    definitions: Mapping[str, TagDefinition] | None = None,
) -> CandidateBuild | None:
    """Compare only like functions, and only like openings for entrances."""
    patterns = _assigned_tags(build.tags, RecordTagRole.PATTERN)
    if not patterns or any(p.assigned_value is not None for p in patterns):
        return None
    editions: frozenset[Edition] = frozenset(
        edition
        for edition in _editions(build)
        if any(tag.edition in (None, edition) and tag.stable_key != "regular" for tag in patterns)
    )
    if not editions:
        return None
    opening = None
    timings = ()
    if isinstance(build, Entrance):
        opening = build.pictured.opening
        if opening is None or 0 in opening:
            return None
        timings = (_entrance_timing(build.pictured, build.timing_convention),)
    restrictions = _eligible_restrictions(build, definitions)
    facts = Candidate(
        build.id,
        completion_at=build.completion_at.to_stdlib() if build.completion_at else None,
        timing_variants=timings,
    )
    if not any(tag.stable_key in OFFICIAL_TAGS.expansion_keys and tag.edition is None for tag in restrictions):
        facts = _with_volume(facts, build.pictured_size)
    return CandidateBuild(
        kind=BuildKind.ENTRANCE if opening else BuildKind.UTILITY,
        candidate=facts,
        editions=editions,
        version_ids=versions,
        restrictions=restrictions,
        types=patterns,
        door_opening=opening,
    )


def door_candidate(
    door: Door,
    *,
    versions: frozenset[int],
    expansion_tags: Mapping[str, TagDefinition] | None = None,
) -> CandidateBuild | None:
    """Compare a fixed door by its measurements, an expandable one by its formulas and a tileable one by its tile.

    An expandable door nobody has written formulas for still competes on speed at its example's
    opening. Returns None when the door has neither formulas nor an opening.
    """
    # Incomplete builds can be saved, but cannot establish a comparable door category.
    form = door.form
    formulas = door.formulas
    match form:
        case ExpandableDoor() if formulas is not None:
            opening = None
        case TileableDoor(tile=tile):
            opening = tile.opening if tile is not None else None
        case _:
            opening = form.pictured.opening
    if formulas is None and opening is None:
        return None
    restrictions = _eligible_restrictions(door, expansion_tags)
    patterns = _assigned_tags(door.tags, RecordTagRole.PATTERN)
    if expansion_tags:
        restrictions = _with_expansion_restrictions(formulas, restrictions, expansion_tags)
    completion_at = door.completion_at.to_stdlib() if door.completion_at is not None else None
    candidate = Candidate(build_id=door.id)
    match form:
        case FixedDoor(measured=measured):
            timing = _entrance_timing(measured, door.timing_convention)
            candidate = _with_volume(
                replace(candidate, completion_at=completion_at, timing_variants=(timing,)), measured.size
            )
        case TileableDoor(tile=tile):
            assert tile is not None
            candidate = _with_tile_volume(replace(candidate, completion_at=completion_at), tile.size)
            restrictions = tuple(
                replace(tag, per_tile=DoorFormKind.from_tag(tag.stable_key) is DoorFormKind.TILEABLE)
                for tag in restrictions
            )
        case ExpandableDoor(example=example) if formulas is None:
            timing = _entrance_timing(example, door.timing_convention)
            candidate = replace(candidate, completion_at=completion_at, timing_variants=(timing,))
        case _:
            pass
    return CandidateBuild(
        kind=BuildKind.DOOR,
        candidate=candidate,
        formulas=formulas,
        timing_convention=door.timing_convention,
        door_opening=opening,
        editions=_editions(door),
        version_ids=versions,
        restrictions=restrictions,
        types=patterns,
        door=DoorCategory(
            wiring_restrictions=(),
            animated_restrictions=(),
            size=_door_size(opening) if opening is not None else "variable",
            types=tuple(pattern.title_tag() for pattern in patterns),
            orientation=door.orientation,
        ),
    )


def _with_expansion_restrictions(
    formulas: ExpansionFormulas | None,
    restrictions: tuple[CandidateTag, ...],
    definitions: Mapping[str, TagDefinition],
) -> tuple[CandidateTag, ...]:
    assigned = {tag.stable_key: tag for tag in restrictions if tag.stable_key in OFFICIAL_TAGS.expansion_keys}
    expandable = OFFICIAL_TAGS.expansion(Expansion.EXPANDABLE).key
    implied: list[tuple[str, Edition | None]] = []
    specific = assigned.get(OFFICIAL_TAGS.expansion(Expansion.INFINITE).key) or assigned.get(
        OFFICIAL_TAGS.expansion(Expansion.FINITE).key
    )
    if specific is not None:
        implied.append((expandable, specific.edition))
    elif formulas is not None:
        implied.append((expandable, None))
        if NormalizedExpansion.from_source(formulas).proves_unbounded_opening():
            implied.append((OFFICIAL_TAGS.expansion(Expansion.INFINITE).key, None))
    for key, edition in implied:
        definition = definitions.get(key)
        if (
            key in assigned
            or definition is None
            or definition.value_type != "none"
            or not _is_record_tag(definition, "restriction")
        ):
            continue
        if definition.edition is not None and edition is not None and definition.edition != edition:
            continue
        restrictions += (_candidate_tag(definition, RecordTagRole.RESTRICTION, edition=edition),)
    return restrictions


def extender_candidate(
    extender: Extender,
    *,
    versions: frozenset[int],
    definitions: Mapping[str, TagDefinition] | None = None,
) -> CandidateBuild | None:
    if extender.orientation is None or extender.extension_length is None:
        return None
    timing = TimingVariant(
        (
            None if extender.retraction_time_approximate else extender.retraction_time,
            None if extender.extension_time_approximate else extender.extension_time,
            None if extender.retraction_reset_time_approximate else extender.retraction_reset_time,
            None if extender.extension_reset_time_approximate else extender.extension_reset_time,
        )
    )
    restrictions = _eligible_restrictions(extender, definitions)
    patterns = _assigned_tags(extender.tags, RecordTagRole.PATTERN)
    is_expandable = any(tag.stable_key == "expandable" and tag.edition is None for tag in restrictions)
    pattern_names: tuple[TitleTerm, ...] = tuple(pattern.title_tag() for pattern in patterns)
    if not pattern_names and extender.extender_type is not None:
        pattern_names = (extender.extender_type,)
    candidate = Candidate(
        build_id=extender.id,
        completion_at=extender.completion_at.to_stdlib() if extender.completion_at is not None else None,
        timing_variants=(timing,),
    )
    if not is_expandable:
        candidate = _with_volume(candidate, extender.pictured_size)
    return CandidateBuild(
        kind=BuildKind.EXTENDER,
        candidate=candidate,
        editions=_editions(extender),
        version_ids=versions,
        restrictions=restrictions,
        types=patterns,
        extender=ExtenderCategory(
            wiring_restrictions=(),
            orientation=extender.orientation,
            length=extender.extension_length,
            types=pattern_names,
        ),
    )


_FLIGHT_RESTRICTIONS = frozenset({"no_slime_or_honey", "no_sticky_piston_blocks"})
"""The restrictions that flying machine records are kept for, both measured from the schematic.

No Entities and No Redstone Blocks are left out because their records would mostly repeat the unrestricted ones,
and Slimeball-less because too few machines meet it.
"""


def flying_machine_candidate(
    build: FlyingMachine,
    *,
    versions: frozenset[int],
    definitions: Mapping[str, TagDefinition] | None = None,
) -> CandidateBuild | None:
    """Compare machines that can fly the same way. Returns None when its movements are unknown."""
    if not build.modes:
        return None
    candidate = Candidate(
        build.id, completion_at=build.completion_at.to_stdlib() if build.completion_at is not None else None
    )
    return CandidateBuild(
        kind=BuildKind.FLYING_MACHINE,
        candidate=_with_volume(candidate, build.pictured_size),
        editions=_editions(build),
        version_ids=versions,
        restrictions=tuple(
            tag for tag in _eligible_restrictions(build, definitions) if tag.stable_key in _FLIGHT_RESTRICTIONS
        ),
        types=(),
        paces=tuple(Flight.paces(build.modes).items()),
    )


def candidate_of(
    build: Build, *, versions: frozenset[int], definitions: Mapping[str, TagDefinition] | None = None
) -> CandidateBuild | None:
    """Project a build of any kind, or return None when it can't enter a category."""
    match build:
        case Door():
            return door_candidate(build, versions=versions, expansion_tags=definitions)
        case Extender():
            return extender_candidate(build, versions=versions, definitions=definitions)
        case FlyingMachine():
            return flying_machine_candidate(build, versions=versions, definitions=definitions)
        case Entrance() | Utility():
            return pattern_candidate(build, versions=versions, definitions=definitions)
        case _:
            return None


def _candidate_tag(definition: TagDefinition, role: RecordTagRole, *, edition: Edition | None = None) -> CandidateTag:
    """Describe a tag without a value; `edition` limits a tag that names none itself."""
    return CandidateTag(
        id=definition.id,
        kind=role,
        name=definition.display_name,
        translations=tuple(sorted((row.locale, row.label) for row in definition.translations)),
        title_rank=definition.title_rank,
        edition=definition.edition or edition,
        restriction_type=definition.restriction_type,
        stable_key=definition.stable_key,
        record_operator=definition.record_operator,
    )


def _assigned_tags(assignments: Sequence[TagAssignment], role: RecordTagRole) -> tuple[CandidateTag, ...]:
    """Describe the official tags of one role, with the values and units the build gave them."""
    return tuple(
        replace(
            _candidate_tag(assignment.definition, role),
            value_type=assignment.value_type,
            assigned_value=assignment.value,
            render_template=assignment.definition.render_template,
            display_unit=assignment.presentation_unit.key if assignment.presentation_unit else None,
            display_scale=display_conversion_scale(
                assignment.definition.canonical_unit_definition, assignment.presentation_unit
            ),
        )
        for assignment in assignments
        if _is_record_tag(assignment.definition, role)
    )


def _eligible_restrictions(build: Build, definitions: Mapping[str, TagDefinition] | None) -> tuple[CandidateTag, ...]:
    """Project weaker tiers without changing the build's submitted tags."""
    assignments = build.tags
    existing = _assigned_tags(assignments, RecordTagRole.RESTRICTION)
    patterns = {
        a.definition.stable_key
        for a in assignments
        if a.definition.semantic_kind == "pattern" and a.definition.stable_key
    }
    skydoor = isinstance(build, Door) and build.orientation == "Skydoor"
    result: list[CandidateTag] = []
    pending = list(reversed(existing))
    seen = {tag.stable_key for tag in existing}
    while pending:
        tag = pending.pop()
        official = OFFICIAL_TAGS.get(tag.stable_key)
        if official is None:
            result.append(tag)
            continue
        if official.conflict(patterns, skydoor=skydoor):
            continue
        result.append(tag)
        parents = (*sorted(OFFICIAL_TAGS.broader_keys([official.key])), *official.implies)
        # Seamless implies flush only for piston extenders (§2.3).
        if isinstance(build, Extender) and official.family and official.family.key == "seamless":
            parents += ("flush",)
        for key in parents:
            if key in seen or not definitions:
                continue
            parent = OFFICIAL_TAGS.get(key)
            definition = definitions.get(key)
            if (
                not parent
                or build.category.value not in parent.applies_to
                or definition is None
                or definition.value_type != "none"
                or not _is_record_tag(definition, "restriction")
                or (definition.edition and tag.edition and definition.edition != tag.edition)
            ):
                continue
            seen.add(key)
            pending.append(_candidate_tag(definition, RecordTagRole.RESTRICTION, edition=tag.edition))
    return tuple(result)


def _is_record_tag(definition: TagDefinition, semantic_kind: str) -> bool:
    return (
        definition.authority == "official"
        and definition.moderation_status == "approved"
        and definition.semantic_kind == semantic_kind
    )


def _door_size(opening: tuple[int, int, int]) -> str:
    return "x".join(map(str, opening if opening[2] > 1 else opening[:2]))
