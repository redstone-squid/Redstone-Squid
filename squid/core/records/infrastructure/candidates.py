"""Read approved builds and project them into record candidates."""

from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from decimal import Decimal

from sqlalchemy import (
    and_,
    func,
    or_,
    select,
    text,
)
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import defer, selectinload

from squid.core.builds.domain import BuildStatus
from squid.core.builds.domain.compatibility import CompatibilityChoice
from squid.core.builds.domain.expansion_evaluation import NormalizedExpansion
from squid.core.builds.models import Build, BuildCompatibleVersion, Door, Extender
from squid.core.catalogue.domain import TitleTerm
from squid.core.records.application.candidates import CandidateBuild, CandidateTag
from squid.core.records.domain import (
    BuildKind,
    Candidate,
    DoorCategory,
    ExtenderCategory,
    TimingVariant,
)
from squid.core.records.models import (
    DoorTimingVariant,
    ExtenderTimingVariant,
    RecordTagRole,
)
from squid.core.tags.domain.keys import (
    EXPANDABLE,
    EXPANSION_TAGS,
    FINITELY_EXPANDABLE,
    INFINITELY_EXPANDABLE,
    TILEABLE_TAGS,
)
from squid.core.tags.infrastructure.loading import assignment_display_options, definition_display_options
from squid.core.tags.models import TagAssignment, TagDefinition, display_conversion_scale
from squid.core.versions.domain import Edition
from squid.core.versions.models import Version


class PostgresRecordCandidateRepository:
    def __init__(self, session: Callable[[], AsyncSession]) -> None:
        self._session = session

    async def begin_computation(self) -> None:
        await self._session().execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ"))

    async def list_confirmed(self, kind: BuildKind) -> Sequence[CandidateBuild]:
        """Load confirmed doors or extenders; return no candidates for unsupported kinds."""
        session = self._session()
        if kind is BuildKind.DOOR:
            return await self._list_doors(session)
        if kind is BuildKind.EXTENDER:
            return await self._list_extenders(session)
        return ()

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
        session = self._session()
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
                Door.submission_status == BuildStatus.APPROVED,
                Door.extra_info["unknown_patterns"][0].is_(None),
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
        expansion_tags = await self._expansion_tags(session)
        versions = await self._version_ids(tuple(door.id for door in doors))
        timings = await self._door_timings(tuple(door.id for door in doors if door.parameterization is None))
        return tuple(
            door_candidate(
                door,
                timings.get(door.id, ()),
                versions=versions.get(door.id, frozenset()),
                bedrock=bedrock,
                expansion_tags=expansion_tags,
                size="variable" if door.parameterization is not None else None,
            )
            for door in doors
        )

    async def bedrock_version_ids(self) -> frozenset[int]:
        return frozenset(await self._session().scalars(select(Version.id).where(Version.edition == "Bedrock")))

    async def _list_doors(self, session: AsyncSession) -> Sequence[CandidateBuild]:
        statement = (
            select(Door)
            .where(
                Door.submission_status == BuildStatus.APPROVED,
                Door.extra_info["unknown_patterns"][0].is_(None),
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
        expansion_tags = await self._expansion_tags(session)
        versions = await self._version_ids(tuple(door.id for door in doors))
        timing_by_build = await self._door_timings(tuple(door.id for door in doors if door.parameterization is None))
        return tuple(
            door_candidate(
                door,
                timing_by_build.get(door.id, ()),
                versions=versions.get(door.id, frozenset()),
                bedrock=bedrock,
                expansion_tags=expansion_tags,
                size="variable" if door.parameterization is not None else None,
            )
            for door in doors
        )

    async def _expansion_tags(self, session: AsyncSession) -> dict[str, TagDefinition]:
        statement = (
            select(TagDefinition)
            .where(TagDefinition.stable_key.in_(EXPANSION_TAGS), ~TagDefinition.withdrawn)
            .options(*definition_display_options())
        )
        return {tag.stable_key: tag for tag in await session.scalars(statement) if _is_record_tag(tag, "restriction")}

    async def _list_extenders(self, session: AsyncSession) -> Sequence[CandidateBuild]:
        statement = (
            select(Extender)
            .where(
                Extender.submission_status == BuildStatus.APPROVED,
                Extender.extra_info["unknown_patterns"][0].is_(None),
            )
            .options(defer(Extender.embedding), selectinload(Extender.tags).options(*assignment_display_options()))
        )
        extenders = tuple((await session.execute(statement)).unique().scalars())
        bedrock = await self.bedrock_version_ids()
        versions = await self._version_ids(tuple(extender.id for extender in extenders))
        timing_by_build = await self._extender_timings(tuple(extender.id for extender in extenders))
        return tuple(
            candidate
            for extender in extenders
            if (
                candidate := extender_candidate(
                    extender,
                    timing_by_build.get(extender.id, ()),
                    versions=versions.get(extender.id, frozenset()),
                    bedrock=bedrock,
                )
            )
            is not None
        )

    async def _version_ids(self, build_ids: tuple[int, ...]) -> dict[int, frozenset[int]]:
        # Plain rows: ORM objects for every compatible version cost seconds across the catalogue.
        rows = await self._session().execute(
            select(BuildCompatibleVersion.build_id, BuildCompatibleVersion.version_id).where(
                BuildCompatibleVersion.build_id.in_(build_ids)
            )
        )
        grouped: dict[int, set[int]] = defaultdict(set)
        for build_id, version_id in rows:
            grouped[build_id].add(version_id)
        return {build_id: frozenset(ids) for build_id, ids in grouped.items()}

    async def _door_timings(
        self,
        build_ids: tuple[int, ...],
    ) -> dict[int, tuple[TimingVariant, ...]]:
        session = self._session()
        if not build_ids:
            return {}
        # The migration copied submitted timings into "legacy" rows. The entrance now owns
        # those values and their precision, so only independent measurements take precedence.
        rows = (
            await session.scalars(
                select(DoorTimingVariant).where(
                    DoorTimingVariant.build_id.in_(build_ids), DoorTimingVariant.label != "legacy"
                )
            )
        ).all()
        grouped: dict[int, list[TimingVariant]] = defaultdict(list)
        for row in rows:
            grouped[row.build_id].append(
                TimingVariant(
                    (
                        row.opening_time,
                        row.visible_opening_time,
                        row.closing_time,
                        row.visible_closing_time,
                        row.opening_reset_time,
                        row.closing_reset_time,
                    )
                )
            )
        return {build_id: tuple(variants) for build_id, variants in grouped.items()}

    async def _extender_timings(
        self,
        build_ids: tuple[int, ...],
    ) -> dict[int, tuple[TimingVariant, ...]]:
        session = self._session()
        if not build_ids:
            return {}
        rows = (
            await session.execute(select(ExtenderTimingVariant).where(ExtenderTimingVariant.build_id.in_(build_ids)))
        ).scalars()
        grouped: dict[int, list[TimingVariant]] = defaultdict(list)
        for row in rows:
            grouped[row.build_id].append(
                TimingVariant(
                    (
                        row.retraction_time,
                        row.extension_time,
                        row.retraction_reset_time,
                        row.extension_reset_time,
                    )
                )
            )
        return {build_id: tuple(variants) for build_id, variants in grouped.items()}


def _editions(build: Door | Extender, versions: frozenset[int], bedrock: frozenset[int]) -> frozenset[Edition]:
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


def door_candidate(
    door: Door,
    timing: tuple[TimingVariant, ...],
    *,
    versions: frozenset[int],
    bedrock: frozenset[int],
    expansion_tags: Mapping[str, TagDefinition] | None = None,
    size: str | None = None,
) -> CandidateBuild:
    # Incomplete builds can be saved, but cannot establish a comparable door category.
    assert door.orientation is not None
    assert size is not None or (door.door_width is not None and door.door_height is not None)
    fallback_timing = TimingVariant(
        (
            None if door.normal_opening_time_approximate else door.normal_opening_time,
            None if door.visible_opening_time_approximate else door.visible_opening_time,
            None if door.normal_closing_time_approximate else door.normal_closing_time,
            None if door.visible_closing_time_approximate else door.visible_closing_time,
            None if door.opening_reset_time_approximate else door.opening_reset_time,
            None if door.closing_reset_time_approximate else door.closing_reset_time,
        )
    )
    restrictions = _restriction_tags(door.tags)
    patterns = _pattern_tags(door.tags)
    has_expansion_tag = any(tag.stable_key in EXPANSION_TAGS and tag.edition is None for tag in restrictions)
    if expansion_tags:
        restrictions = _with_expansion_restrictions(door, restrictions, expansion_tags)
    candidate = Candidate(
        build_id=door.id,
        completion_at=door.completion_at.to_stdlib()
        if door.completion_at is not None and door.parameterization is None
        else None,
        timing_variants=(timing or (fallback_timing,)) if door.parameterization is None else (),
    )
    if not has_expansion_tag and door.parameterization is None:
        candidate = _with_build_volume(candidate, door)
    return CandidateBuild(
        kind=BuildKind.DOOR,
        candidate=candidate,
        parameterization=door.parameterization,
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
    assigned = {tag.stable_key: tag for tag in restrictions if tag.stable_key in EXPANSION_TAGS}
    implied: list[tuple[str, Edition | None]] = []
    specific = assigned.get(INFINITELY_EXPANDABLE) or assigned.get(FINITELY_EXPANDABLE)
    if specific is not None:
        implied.append((EXPANDABLE, specific.edition))
    elif door.parameterization is not None and not any(tag.stable_key in TILEABLE_TAGS for tag in restrictions):
        implied.append((EXPANDABLE, None))
        if NormalizedExpansion.from_source(door.parameterization).proves_unbounded_opening():
            implied.append((INFINITELY_EXPANDABLE, None))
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
    timing: tuple[TimingVariant, ...],
    *,
    versions: frozenset[int],
    bedrock: frozenset[int],
) -> CandidateBuild | None:
    if extender.orientation is None or extender.extension_length is None:
        return None
    # As for doors, measured variants take precedence over the submitted timing.
    fallback_timing = TimingVariant((extender.retraction_time, extender.extension_time, None, None))
    restrictions = _restriction_tags(extender.tags)
    patterns = _pattern_tags(extender.tags)
    is_expandable = any(tag.stable_key == "expandable" and tag.edition is None for tag in restrictions)
    type_names: tuple[TitleTerm, ...] = tuple(pattern.title_tag() for pattern in patterns)
    if not type_names and extender.extender_type is not None:
        type_names = (extender.extender_type,)
    candidate = Candidate(
        build_id=extender.id,
        completion_at=extender.completion_at.to_stdlib() if extender.completion_at is not None else None,
        timing_variants=timing or (fallback_timing,),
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
