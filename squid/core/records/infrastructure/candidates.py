"""Read approved builds and project them into record candidates."""

from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from decimal import Decimal

from sqlalchemy import (
    ColumnElement,
    and_,
    func,
    or_,
    select,
    text,
)
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import defer, selectinload

from squid.core.builds.domain import BuildCategory, BuildStatus
from squid.core.builds.domain.compatibility import CompatibilityChoice
from squid.core.builds.domain.expansion_evaluation import NormalizedExpansion
from squid.core.builds.domain.timing import TimingConvention
from squid.core.builds.models import Build, BuildCompatibleVersion, Door, Entrance, Extender, Utility
from squid.core.catalogue.domain import TitleTerm
from squid.core.records.application.candidates import CandidateBuild, CandidateTag
from squid.core.records.domain import (
    BuildKind,
    Candidate,
    DoorCategory,
    ExtenderCategory,
    TimingVariant,
)
from squid.core.records.models import RecordTagRole
from squid.core.tags.domain.official import Expansion, Trait
from squid.core.tags.infrastructure.loading import assignment_display_options, definition_display_options
from squid.core.tags.models import TagAssignment, TagDefinition, display_conversion_scale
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
            return await self._list_doors(session)
        if kind is BuildKind.EXTENDER:
            return await self._list_extenders(session)
        model = Entrance if kind is BuildKind.ENTRANCE else Utility
        # The entrances table also holds each door's timing and opening facts.
        rows = await session.scalars(
            select(model)
            .where(_competes(model), model.category == BuildCategory(kind.value.title()))
            .options(defer(model.embedding), selectinload(model.tags).options(*assignment_display_options()))
        )
        builds = tuple(rows.unique())
        bedrock = await self.bedrock_version_ids()
        definitions = await self._restriction_definitions(session)
        versions = await self._version_ids(tuple(build.id for build in builds))
        return tuple(
            candidate
            for build in builds
            if (
                candidate := pattern_candidate(
                    build, versions=versions.get(build.id, frozenset()), bedrock=bedrock, definitions=definitions
                )
            )
            is not None
        )

    async def get(self, build_id: int) -> CandidateBuild | None:
        session = self._active_session()
        door = await session.scalar(
            select(Door)
            .where(Door.id == build_id, _competes(Door), Door.orientation.is_not(None))
            .options(defer(Door.embedding), selectinload(Door.tags).options(*assignment_display_options()))
        )
        bedrock = await self.bedrock_version_ids()
        versions = (await self._version_ids((build_id,))).get(build_id, frozenset())
        if door is not None:
            if door.parameterization is None and (door.door_width is None or door.door_height is None):
                return None
            return door_candidate(
                door,
                versions=versions,
                bedrock=bedrock,
                expansion_tags=await self._restriction_definitions(session),
                size="variable" if door.parameterization is not None else None,
            )
        extender = await session.scalar(
            select(Extender)
            .where(Extender.id == build_id, _competes(Extender))
            .options(defer(Extender.embedding), selectinload(Extender.tags).options(*assignment_display_options()))
        )
        if extender is not None:
            return extender_candidate(
                extender, versions=versions, bedrock=bedrock, definitions=await self._restriction_definitions(session)
            )
        build = await session.scalar(
            select(Build)
            .where(
                Build.id == build_id,
                _competes(Build),
                Build.category.in_((BuildCategory.ENTRANCE, BuildCategory.UTILITY)),
            )
            .options(defer(Build.embedding), selectinload(Build.tags).options(*assignment_display_options()))
        )
        return (
            pattern_candidate(
                build, versions=versions, bedrock=bedrock, definitions=await self._restriction_definitions(session)
            )
            if isinstance(build, Entrance | Utility)
            else None
        )

    async def list_for_door_widths(
        self,
        height: int,
        depth: int,
        orientation: str,
        version_id: int | None,
        *,
        edition: Edition = "Java",
        minimum: int,
        maximum: int | None,
    ) -> Sequence[CandidateBuild]:
        """Read fixed doors in a width interval and all potentially matching families."""
        session = self._active_session()
        # Related facts use separate SELECTs, so pin their view before reading.
        await session.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
        fixed_domain = and_(
            Door.door_width >= minimum,
            Door.door_height == height,
            func.coalesce(Door.door_depth, 1) == depth,
        )
        if maximum is not None:
            fixed_domain = and_(fixed_domain, Door.door_width <= maximum)
        statement = (
            select(Door)
            .where(
                _competes(Door),
                Door.orientation == orientation,
                or_(Door.parameterization.is_not(None), fixed_domain),
            )
            .options(defer(Door.embedding), selectinload(Door.tags).options(*assignment_display_options()))
            .order_by(Door.id)
        )
        if version_id is not None:
            statement = statement.where(
                Door.compatible_versions.any(version_id=version_id),
                select(Version.id).where(Version.id == version_id, Version.edition == edition).exists(),
            )
        doors = tuple((await session.execute(statement)).unique().scalars())
        bedrock = await self.bedrock_version_ids()
        expansion_tags = await self._restriction_definitions(session)
        versions = await self._version_ids(tuple(door.id for door in doors))
        return tuple(
            door_candidate(
                door,
                versions=versions.get(door.id, frozenset()),
                bedrock=bedrock,
                expansion_tags=expansion_tags,
                size="variable" if door.parameterization is not None else None,
            )
            for door in doors
        )

    async def bedrock_version_ids(self) -> frozenset[int]:
        return frozenset(await self._active_session().scalars(select(Version.id).where(Version.edition == "Bedrock")))

    async def _list_doors(self, session: AsyncSession) -> Sequence[CandidateBuild]:
        statement = (
            select(Door)
            .where(
                _competes(Door),
                or_(
                    Door.parameterization.is_not(None),
                    and_(Door.door_width.is_not(None), Door.door_height.is_not(None)),
                ),
                Door.orientation.is_not(None),
            )
            .options(defer(Door.embedding), selectinload(Door.tags).options(*assignment_display_options()))
        )
        doors = tuple((await session.execute(statement)).unique().scalars())
        bedrock = await self.bedrock_version_ids()
        expansion_tags = await self._restriction_definitions(session)
        versions = await self._version_ids(tuple(door.id for door in doors))
        return tuple(
            door_candidate(
                door,
                versions=versions.get(door.id, frozenset()),
                bedrock=bedrock,
                expansion_tags=expansion_tags,
                size="variable" if door.parameterization is not None else None,
            )
            for door in doors
        )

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

    async def _list_extenders(self, session: AsyncSession) -> Sequence[CandidateBuild]:
        statement = (
            select(Extender)
            .where(
                _competes(Extender),
            )
            .options(defer(Extender.embedding), selectinload(Extender.tags).options(*assignment_display_options()))
        )
        extenders = tuple((await session.execute(statement)).unique().scalars())
        bedrock = await self.bedrock_version_ids()
        definitions = await self._restriction_definitions(session)
        versions = await self._version_ids(tuple(extender.id for extender in extenders))
        return tuple(
            candidate
            for extender in extenders
            if (
                candidate := extender_candidate(
                    extender,
                    versions=versions.get(extender.id, frozenset()),
                    definitions=definitions,
                    bedrock=bedrock,
                )
            )
            is not None
        )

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


def _editions(build: Build, versions: frozenset[int], bedrock: frozenset[int]) -> frozenset[Edition]:
    if declaration := build.compatibility:
        return frozenset(entry.edition for entry in declaration.editions)
    release = CompatibilityChoice.parse(build.version_spec or "").version.lower()
    editions: set[Edition] = set()
    if versions & bedrock or "bedrock" in release:
        editions.add("Bedrock")
    if versions - bedrock or "java" in release or not editions:
        editions.add("Java")
    return frozenset(editions)


def _with_build_volume(candidate: Candidate, build: Build) -> Candidate:
    volume, approximate = build.catalogue_volume
    if build.volume_conflict:
        return candidate
    if volume is not None and not approximate:
        return replace(candidate, fixed_volume=volume)
    if not build.dimensions_approximate:
        return candidate.with_dimensions(*build.dimensions)
    return candidate


def _competes(model: type[Build]) -> ColumnElement[bool]:
    """Match approved builds whose patterns all resolved, without a tag that excludes them from records."""
    excluded = (
        select(TagAssignment.build_id)
        .join(TagDefinition, TagDefinition.id == TagAssignment.tag_id)
        .where(
            TagAssignment.build_id == model.id,
            TagDefinition.stable_key.in_(OFFICIAL_TAGS.with_trait(Trait.EXCLUDED_FROM_RECORDS)),
        )
    )
    return and_(
        model.submission_status == BuildStatus.APPROVED,
        model.extra_info["unknown_patterns"][0].is_(None),
        ~excluded.exists(),
    )


def _entrance_timing(door: Entrance) -> TimingVariant:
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
            door.timing_convention,
        )
    )


def pattern_candidate(
    build: Entrance | Utility,
    *,
    versions: frozenset[int],
    bedrock: frozenset[int],
    definitions: Mapping[str, TagDefinition] | None = None,
) -> CandidateBuild | None:
    """Compare only like functions, and only like openings for entrances."""
    patterns = _pattern_tags(build.tags)
    if not patterns or any(p.assigned_value is not None for p in patterns):
        return None
    editions: frozenset[Edition] = frozenset(
        edition
        for edition in _editions(build, versions, bedrock)
        if any(tag.edition in (None, edition) and tag.stable_key != "regular" for tag in patterns)
    )
    if not editions:
        return None
    opening = None
    timings = ()
    if isinstance(build, Entrance):
        if not build.door_width or not build.door_height:
            return None
        opening = (build.door_width, build.door_height, build.door_depth or 1)
        timings = (_entrance_timing(build),)
    restrictions = _eligible_restrictions(build, definitions)
    facts = Candidate(
        build.id,
        completion_at=build.completion_at.to_stdlib() if build.completion_at else None,
        timing_variants=timings,
    )
    if not any(tag.stable_key in OFFICIAL_TAGS.expansion_keys and tag.edition is None for tag in restrictions):
        facts = _with_build_volume(facts, build)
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
    bedrock: frozenset[int],
    expansion_tags: Mapping[str, TagDefinition] | None = None,
    size: str | None = None,
) -> CandidateBuild:
    # Incomplete builds can be saved, but cannot establish a comparable door category.
    assert door.orientation is not None
    assert size is not None or (door.door_width is not None and door.door_height is not None)
    timing = _entrance_timing(door)
    restrictions = _eligible_restrictions(door, expansion_tags)
    patterns = _pattern_tags(door.tags)
    has_expansion_tag = any(
        tag.stable_key in OFFICIAL_TAGS.expansion_keys and tag.edition is None for tag in restrictions
    )
    if expansion_tags:
        restrictions = _with_expansion_restrictions(door, restrictions, expansion_tags)
    candidate = Candidate(
        build_id=door.id,
        completion_at=door.completion_at.to_stdlib()
        if door.completion_at is not None and door.parameterization is None
        else None,
        timing_variants=(timing,) if door.parameterization is None else (),
    )
    if not has_expansion_tag and door.parameterization is None:
        candidate = _with_build_volume(candidate, door)
    return CandidateBuild(
        kind=BuildKind.DOOR,
        candidate=candidate,
        parameterization=door.parameterization,
        timing_convention=door.timing_convention,
        door_opening=(door.door_width, door.door_height, door.door_depth or 1)
        if door.parameterization is None and door.door_width is not None and door.door_height is not None
        else None,
        editions=_editions(door, versions, bedrock),
        version_ids=versions,
        restrictions=restrictions,
        types=patterns,
        door=DoorCategory(
            wiring_restrictions=(),
            animated_restrictions=(),
            size=size if size is not None else _door_size(door),
            types=tuple(pattern.title_tag() for pattern in patterns),
            orientation=door.orientation,
        ),
    )


def _with_expansion_restrictions(
    door: Door, restrictions: tuple[CandidateTag, ...], definitions: Mapping[str, TagDefinition]
) -> tuple[CandidateTag, ...]:
    assigned = {tag.stable_key: tag for tag in restrictions if tag.stable_key in OFFICIAL_TAGS.expansion_keys}
    expandable = OFFICIAL_TAGS.expansion(Expansion.EXPANDABLE).key
    implied: list[tuple[str, Edition | None]] = []
    specific = assigned.get(OFFICIAL_TAGS.expansion(Expansion.INFINITE).key) or assigned.get(
        OFFICIAL_TAGS.expansion(Expansion.FINITE).key
    )
    if specific is not None:
        implied.append((expandable, specific.edition))
    elif door.parameterization is not None and not any(
        OFFICIAL_TAGS.has(tag.stable_key, Trait.TILEABLE) for tag in restrictions
    ):
        implied.append((expandable, None))
        if NormalizedExpansion.from_source(door.parameterization).proves_unbounded_opening():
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
        restrictions += (
            CandidateTag(
                id=definition.id,
                kind=RecordTagRole.RESTRICTION,
                name=definition.display_name,
                translations=tuple(sorted((row.locale, row.label) for row in definition.translations)),
                title_rank=definition.title_rank,
                edition=definition.edition or edition,
                restriction_type=definition.restriction_type,
                stable_key=key,
                record_operator=definition.record_operator,
            ),
        )
    return restrictions


def extender_candidate(
    extender: Extender,
    *,
    versions: frozenset[int],
    bedrock: frozenset[int],
    definitions: Mapping[str, TagDefinition] | None = None,
) -> CandidateBuild | None:
    if extender.orientation is None or extender.extension_length is None:
        return None
    timing = TimingVariant(
        (
            extender.retraction_time,
            extender.extension_time,
            extender.retraction_reset_time,
            extender.extension_reset_time,
        )
    )
    restrictions = _eligible_restrictions(extender, definitions)
    patterns = _pattern_tags(extender.tags)
    is_expandable = any(tag.stable_key == "expandable" and tag.edition is None for tag in restrictions)
    type_names: tuple[TitleTerm, ...] = tuple(pattern.title_tag() for pattern in patterns)
    if not type_names and extender.extender_type is not None:
        type_names = (extender.extender_type,)
    candidate = Candidate(
        build_id=extender.id,
        completion_at=extender.completion_at.to_stdlib() if extender.completion_at is not None else None,
        timing_variants=(timing,),
    )
    if not is_expandable:
        candidate = _with_build_volume(candidate, extender)
    return CandidateBuild(
        kind=BuildKind.EXTENDER,
        candidate=candidate,
        editions=_editions(extender, versions, bedrock),
        version_ids=versions,
        restrictions=restrictions,
        types=patterns,
        extender=ExtenderCategory(
            wiring_restrictions=(),
            orientation=extender.orientation,
            length=extender.extension_length,
            types=type_names,
        ),
    )


def _restriction_tags(assignments: Sequence[TagAssignment]) -> tuple[CandidateTag, ...]:
    return tuple(
        CandidateTag(
            id=assignment.tag_id,
            kind=RecordTagRole.RESTRICTION,
            name=assignment.definition.display_name,
            translations=tuple(sorted((row.locale, row.label) for row in assignment.definition.translations)),
            title_rank=assignment.definition.title_rank,
            edition=assignment.definition.edition,
            restriction_type=assignment.definition.restriction_type,
            stable_key=assignment.definition.stable_key,
            value_type=assignment.value_type,
            assigned_value=_assignment_value(assignment),
            record_operator=assignment.definition.record_operator,
            render_template=assignment.definition.render_template,
            display_unit=assignment.presentation_unit.key if assignment.presentation_unit else None,
            display_scale=display_conversion_scale(
                assignment.definition.canonical_unit_definition, assignment.presentation_unit
            ),
        )
        for assignment in assignments
        if _is_record_tag(assignment.definition, "restriction")
    )


def _eligible_restrictions(build: Build, definitions: Mapping[str, TagDefinition] | None) -> tuple[CandidateTag, ...]:
    """Project weaker tiers without changing the build's submitted tags."""
    assignments = build.tags
    existing = _restriction_tags(assignments)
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
            pending.append(
                CandidateTag(
                    id=definition.id,
                    kind=RecordTagRole.RESTRICTION,
                    name=definition.display_name,
                    translations=tuple(sorted((row.locale, row.label) for row in definition.translations)),
                    title_rank=definition.title_rank,
                    edition=definition.edition or tag.edition,
                    restriction_type=definition.restriction_type,
                    stable_key=key,
                    record_operator=definition.record_operator,
                )
            )
    return tuple(result)


def _pattern_tags(assignments: Sequence[TagAssignment]) -> tuple[CandidateTag, ...]:
    return tuple(
        CandidateTag(
            id=assignment.tag_id,
            kind=RecordTagRole.PATTERN,
            name=assignment.definition.display_name,
            translations=tuple(sorted((row.locale, row.label) for row in assignment.definition.translations)),
            title_rank=assignment.definition.title_rank,
            edition=assignment.definition.edition,
            stable_key=assignment.definition.stable_key,
            value_type=assignment.value_type,
            assigned_value=_assignment_value(assignment),
            render_template=assignment.definition.render_template,
            display_unit=assignment.presentation_unit.key if assignment.presentation_unit else None,
            display_scale=display_conversion_scale(
                assignment.definition.canonical_unit_definition, assignment.presentation_unit
            ),
        )
        for assignment in assignments
        if _is_record_tag(assignment.definition, "pattern")
    )


def _is_record_tag(definition: TagDefinition, semantic_kind: str) -> bool:
    return (
        definition.authority == "official"
        and definition.moderation_status == "approved"
        and definition.semantic_kind == semantic_kind
    )


def _assignment_value(assignment: TagAssignment) -> Decimal | str | bool | None:
    if assignment.value_type == "numeric":
        return assignment.numeric_value
    if assignment.value_type == "text":
        return assignment.text_value
    if assignment.value_type == "boolean":
        return assignment.boolean_value
    return None


def _door_size(door: Door) -> str:
    if door.door_depth is not None and door.door_depth > 1:
        return f"{door.door_width}x{door.door_height}x{door.door_depth}"
    return f"{door.door_width}x{door.door_height}"
