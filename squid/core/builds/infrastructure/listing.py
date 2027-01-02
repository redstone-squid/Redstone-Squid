"""Predicates shared by authoritative catalogue listings and indexed build search."""

import asyncio
import operator
import uuid
from collections.abc import Callable, Iterable, Iterator, Sequence
from functools import reduce
from typing import Any, Literal, cast

from sqlalchemy import (
    BigInteger,
    ColumnElement,
    Double,
    Select,
    SQLColumnExpression,
    Subquery,
    Text,
    and_,
    case,
    column,
    func,
    literal,
    not_,
    or_,
    select,
    table,
    true,
)
from sqlalchemy import cast as sql_cast
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from squid.core.builds.domain import (
    FLIPPABLE_ORIENTATIONS,
    AttachmentKind,
    BuildListFilters,
    BuildStatus,
    DoorOpeningFilter,
    DoorOrientation,
)
from squid.core.builds.domain.door_openings import DoorMatch
from squid.core.builds.domain.models import BuildKind
from squid.core.builds.domain.opening_filter import SUGGESTED_OPENINGS, OpeningChoice
from squid.core.builds.domain.tags import UnresolvedTagKind
from squid.core.builds.domain.timing import ENTRANCE_MOVEMENTS, ENTRANCE_RESETS, EXTENDER_TIMINGS, TIMING_FIELDS
from squid.core.builds.models import (
    Build,
    BuildCompatibleVersion,
    BuildCredit,
    BuildLink,
    BuildUnresolvedTag,
    Door,
    Entrance,
    Extender,
    FlyingMachine,
    FlyingMachineMode,
)
from squid.core.creators.infrastructure.attribution import attributed_credits, creator_public_ids
from squid.core.filters import MatchMode, MeasurementBounds, SetMatchMode
from squid.core.media.domain.models import IMAGE_CONTENT_TYPES, VIDEO_CONTENT_TYPES
from squid.core.schematics.domain.flight import Flight
from squid.core.schematics.models import BuildSchematic
from squid.core.tags.domain import TagSemanticKind
from squid.core.tags.models import TagAssignment, TagDefinition, TagImplication, TagSlug
from squid.core.tags.official import OFFICIAL_TAGS
from squid.core.versions.domain import Edition
from squid.core.versions.models import Version

_LARGEST = 2**63 - 1
MOVEMENT_MEASUREMENTS = frozenset({"speed", "push_limit", "pinhole_size"})
"""Measurements of a flying machine's movements, which `best_movement` bounds together."""
_retained_media = table("build_retained_media", column("build_id", BigInteger), column("content_type", Text))


def filter_build_listing[S: Select[*tuple[Any, ...]]](
    statement: S,
    *,
    statuses: frozenset[BuildStatus],
    submitter_account_id: int | None,
    filters: BuildListFilters,
) -> S:
    """Apply the status and submitter visibility policy shared by page and count queries."""
    statement = statement.where(Build.submission_status.in_(statuses))
    if submitter_account_id is not None:
        statement = statement.where(Build.submitter_account_id == submitter_account_id)
    if filters.categories:
        statement = statement.where(Build.category.in_(filters.categories))
    if filters.edition:
        statement = statement.where(_in_edition(filters.edition))
    for versions in filters.version_match.groups(filters.version_ids):
        statement = statement.where(
            select(BuildCompatibleVersion.build_id)
            .where(BuildCompatibleVersion.build_id == Build.id, BuildCompatibleVersion.version_id.in_(versions))
            .exists()
        )
    if filters.version is not None:
        statement = statement.where(
            select(BuildCompatibleVersion.build_id)
            .join(Version, Version.id == BuildCompatibleVersion.version_id)
            .where(BuildCompatibleVersion.build_id == Build.id, Version.numbered(filters.version, filters.edition))
            .exists()
        )
    # A name and an account must describe the same credit. Each required name
    # or account can use a different credit to satisfy its own group.
    creator_mode = MatchMode.ANY if filters.creator_match == SetMatchMode.ANY else MatchMode.ALL
    if filters.creator_name_ids and filters.creator_match == SetMatchMode.EXACT:
        statement = statement.where(
            ~select(BuildCredit.id)
            .where(
                BuildCredit.build_id == Build.id,
                or_(BuildCredit.name_id.is_(None), BuildCredit.name_id.not_in(filters.creator_name_ids)),
            )
            .exists()
        )
    credit_groups = dict.fromkeys(
        [(names, filters.public_account_ids) for names in creator_mode.groups(filters.creator_name_ids)]
        + [
            (filters.creator_name_ids, accounts)
            for accounts in filters.account_match.groups(filters.public_account_ids)
        ]
    )
    for names, accounts in credit_groups:
        statement = statement.where(_has_credit(names, accounts, unattributed=filters.unattributed))
    # Name subtype tables explicitly so SQLAlchemy leaves the parent build in the outer query.
    if filters.extender_directions:
        statement = statement.where(
            select(Extender.build_id)
            .select_from(Extender.__table__)
            .where(Extender.build_id == Build.id, Extender.orientation.in_(filters.extender_directions))
            .correlate(Build)
            .exists()
        )
    if filters.door_orientations:
        statement = statement.where(
            select(Door.build_id)
            .select_from(Door.__table__)
            .where(Door.build_id == Build.id, _has_door_type(filters.door_orientations))
            .correlate(Build)
            .exists()
        )
    families = filters.door_families or ()
    if filters.flight is not None or any(name in MOVEMENT_MEASUREMENTS for name, _, _ in filters.measurements):
        statement = statement.where(
            Build.category == BuildKind.FLYING_MACHINE,
            best_movement("speed", filters.flight, filters.measurements).is_not(None),
        )
    statement = filter_measurements(statement, filters.measurements, families).where(
        *has_attachments(filters.attachments)
    )
    if conditions := door_opening_conditions(
        filters.door_opening,
        Entrance.door_width,
        Entrance.door_height,
        func.coalesce(Entrance.door_depth, 1),
        flippable=Door.orientation.in_(FLIPPABLE_ORIENTATIONS),
    ):
        fixed = (
            select(Entrance.build_id)
            .select_from(Entrance.__table__)
            .outerjoin(Door.__table__, Door.build_id == Entrance.build_id)
            .where(Entrance.build_id == Build.id, *conditions)
        )
        matches = or_(fixed.exists(), Build.id.in_([family.build_id for family in families]))
        statement = statement.where(Build.category.in_((BuildKind.DOOR, BuildKind.ENTRANCE)), matches)
    assigned = (
        select(TagAssignment.tag_id)
        .join(TagDefinition, TagDefinition.id == TagAssignment.tag_id)
        .where(TagAssignment.build_id == Build.id)
        .correlate(Build)
    )
    if filters.pattern_slugs or filters.pattern_match is SetMatchMode.EXACT:
        statement = statement.where(
            *_tag_set_conditions(
                assigned.where(TagDefinition.semantic_kind == TagSemanticKind.PATTERN),
                filters.pattern_slugs,
                filters.pattern_match,
                implied=False,
                kind="pattern",
            )
        )
    if filters.restriction_slugs or filters.restriction_match is SetMatchMode.EXACT:
        restrictions = assigned.where(TagDefinition.semantic_kind == TagSemanticKind.RESTRICTION)
        if filters.restriction_match is SetMatchMode.EXACT:
            # A trapdoor's restriction is its door type, so it doesn't count as one left unchosen.
            restrictions = restrictions.where(
                or_(
                    TagDefinition.stable_key != OFFICIAL_TAGS.trapdoor.key,
                    TagDefinition.slug.in_(filters.restriction_slugs),
                )
            )
        statement = statement.where(
            *_tag_set_conditions(
                restrictions,
                filters.restriction_slugs,
                filters.restriction_match,
                implied=True,
                kind="restriction",
            )
        )
    requested_tags = [select(TagDefinition.id).where(TagDefinition.id == tag_id) for tag_id in filters.tag_ids]
    requested_tags.extend(
        select(TagDefinition.id).join(TagSlug, TagSlug.tag_id == TagDefinition.id).where(TagSlug.slug == slug)
        for slug in filters.tag_slugs
    )
    tag_conditions = tuple(
        select(TagAssignment.tag_id)
        .where(
            TagAssignment.build_id == Build.id,
            TagImplication.meets(requested, TagAssignment.tag_id, Build.category),
        )
        .exists()
        for requested in requested_tags
    )
    for group in filters.tag_match.groups(tag_conditions):
        statement = statement.where(or_(*group))
    return statement


def at_chosen_opening(
    column: ColumnElement[int | None] | SQLColumnExpression[int | None], name: str, families: Iterable[DoorMatch]
) -> ColumnElement[int | None]:
    """`column`, or the `DoorAtOpening` field `name` for the families measured at a filter's one opening."""
    known = {
        family.build_id: literal(min(value, _LARGEST), BigInteger)
        for family in families
        if family.chosen is not None and (value := getattr(family.chosen, name)) is not None
    }
    return case(known, value=Build.id, else_=column) if known else sql_cast(column, BigInteger)


def best_movement(
    measurement: Literal["speed", "pinhole_size"], flight: Flight | None, measurements: MeasurementBounds
) -> ColumnElement[float | None]:
    """The highest speed or smallest pinhole with which the enclosing query's `Build` can do `flight`.

    Only movements that fit the bounds on movements count, and without a `flight` any of them does.
    Where a flight needs several directions, the worst of them counts, as in `Flight.paces`. Null
    when the build can't do it, or nobody has measured it.
    """
    there, back = aliased(FlyingMachineMode), aliased(FlyingMachineMode)
    faster = measurement == "speed"
    best, worst = (func.max, func.least) if faster else (func.min, func.greatest)
    value, returning = (getattr(mode, measurement) for mode in (there, back))

    def counts(mode: type[FlyingMachineMode]) -> ColumnElement[bool]:
        bounds = (
            bound
            for name, low, high in measurements
            if name in MOVEMENT_MEASUREMENTS
            for bound in _within(getattr(mode, name), low, high)
        )
        return and_(mode.build_id == Build.id, getattr(mode, measurement).is_not(None), *bounds)

    along_x = and_(there.dy == 0, there.dz == 0)
    along_y = and_(there.dx == 0, there.dz == 0)
    along_z = and_(there.dx == 0, there.dy == 0)
    horizontal = or_(along_x, along_z)
    diagonal = not_(or_(along_x, along_y, along_z))

    def one_way(*conditions: ColumnElement[bool]) -> ColumnElement[float | None]:
        return (
            select(sql_cast(best(value), Double))
            .where(counts(there), *conditions)
            .correlate_except(there)
            .scalar_subquery()
        )

    def two_way(along: ColumnElement[bool]) -> ColumnElement[float | None]:
        step_there, step_back = (func.gcd(func.gcd(mode.dx, mode.dy), mode.dz) for mode in (there, back))
        opposite = and_(
            back.dx / step_back == -there.dx / step_there,
            back.dy / step_back == -there.dy / step_there,
            back.dz / step_back == -there.dz / step_there,
        )
        return (
            select(sql_cast(best(worst(value, returning)), Double))
            .select_from(there)
            .join(back, and_(counts(back), opposite))
            .where(counts(there), along)
            .correlate_except(there, back)
            .scalar_subquery()
        )

    match flight:
        case None:
            return one_way()
        case Flight.HORIZONTAL:
            return one_way(horizontal)
        case Flight.HORIZONTAL_2_WAY:
            return two_way(horizontal)
        case Flight.HORIZONTAL_4_WAY:
            ways = [
                one_way(along, axis > 0 if forward else axis < 0)
                for along, axis in ((along_x, there.dx), (along_z, there.dz))
                for forward in (True, False)
            ]
            # `least` and `greatest` skip nulls, but every way is needed.
            return case((and_(*(way.is_not(None) for way in ways)), worst(*ways)))
        case Flight.UPWARD:
            return one_way(along_y, there.dy > 0)
        case Flight.DOWNWARD:
            return one_way(along_y, there.dy < 0)
        case Flight.VERTICAL_2_WAY:
            return two_way(along_y)
        case Flight.DIAGONAL:
            return one_way(diagonal)
        case Flight.DIAGONAL_2_WAY:
            return two_way(diagonal)


def _within(column: SQLColumnExpression[Any], low: float | None, high: float | None) -> list[ColumnElement[bool]]:
    return [
        *(() if low is None else (column >= low,)),
        *(() if high is None else (column <= high,)),
    ]


def filter_measurements[S: Select[*tuple[Any, ...]]](
    statement: S, measurements: MeasurementBounds, families: Sequence[DoorMatch] = ()
) -> S:
    """Apply all bounds to one build, including when it holds a record. `best_movement` covers those on movements."""
    measurements = tuple(bounds for bounds in measurements if bounds[0] not in MOVEMENT_MEASUREMENTS)
    if not measurements:
        return statement
    columns: dict[
        str, tuple[SQLColumnExpression[int | None], type[Entrance] | type[Extender] | type[FlyingMachine] | None]
    ] = {
        "width": (Build.width, None),
        "height": (Build.height, None),
        "depth": (Build.depth, None),
        "volume": (at_chosen_opening(Build.catalogue_volume_order(), "volume", families), None),
        "length": (Extender.extension_length, Extender),
        "piston_count": (FlyingMachine.piston_count, FlyingMachine),
        **{
            TIMING_FIELDS[name]: (
                Build.newest_timing_expression(
                    at_chosen_opening(getattr(Entrance, name), TIMING_FIELDS[name], families)
                ),
                Entrance,
            )
            for name in ENTRANCE_MOVEMENTS
        },
        **{
            TIMING_FIELDS[name]: (at_chosen_opening(getattr(Entrance, name), TIMING_FIELDS[name], families), Entrance)
            for name in ENTRANCE_RESETS
        },
        **{TIMING_FIELDS[name]: (getattr(Extender, name), Extender) for name in EXTENDER_TIMINGS},
    }
    for name, low, high in measurements:
        column, subtype = columns[name]
        bounds = _within(column, low, high)
        if subtype is None:
            statement = statement.where(*bounds)
        else:
            statement = statement.where(
                select(subtype.build_id)
                .select_from(subtype.__table__)
                .where(subtype.build_id == Build.id, *bounds)
                .correlate(Build)
                .exists()
            )
    return statement


def has_attachments(kinds: Sequence[AttachmentKind]) -> list[ColumnElement[bool]]:
    """Require every kind on the same build."""
    uploads = {AttachmentKind.IMAGE: IMAGE_CONTENT_TYPES, AttachmentKind.VIDEO: VIDEO_CONTENT_TYPES}
    conditions = []
    for kind in kinds:
        if kind is AttachmentKind.SCHEMATIC:
            stored = select(BuildSchematic.build_id).where(BuildSchematic.public())
        else:
            stored = select(_retained_media.c.build_id).where(_retained_media.c.content_type.in_(uploads[kind]))
        linked = select(BuildLink.build_id).where(BuildLink.media_type == kind.value)
        conditions.append(or_(Build.id.in_(linked), Build.id.in_(stored)))
    return conditions


def _tag_set_conditions(
    tags: Select[int], slugs: tuple[str, ...], match: SetMatchMode, *, implied: bool, kind: UnresolvedTagKind
) -> list[ColumnElement[bool]]:
    """Compare `slugs` with the build's `tags`, assigned tag IDs of one kind correlated to `Build`.

    With `implied`, ANY and ALL also accept a tag that implies a chosen one, such as a stronger
    restriction tier. EXACT compares the tags as assigned and rejects builds with unrecognised
    ones of `kind`, so with no slugs it keeps builds without tags of the kind.
    """

    def named(*where: ColumnElement[bool]) -> Select[int]:
        # Selecting TagDefinition here would correlate with the TagDefinition in `tags`.
        return cast(Select[int], select(TagSlug.tag_id).where(TagSlug.tag_id.is_not(None), *where))

    def has(chosen: Select[int]) -> ColumnElement[bool]:
        if implied and match is not SetMatchMode.EXACT:
            return tags.where(TagImplication.meets(chosen, TagAssignment.tag_id, Build.category)).exists()
        return tags.where(TagAssignment.tag_id.in_(chosen)).exists()

    if match is SetMatchMode.ANY:
        return [has(named(TagSlug.slug.in_(slugs)))]
    conditions = [has(named(TagSlug.slug == slug)) for slug in slugs]
    if match is SetMatchMode.EXACT:
        conditions += [
            ~tags.where(TagAssignment.tag_id.not_in(named(TagSlug.slug.in_(slugs)))).exists(),
            ~select(BuildUnresolvedTag.build_id)
            .where(BuildUnresolvedTag.build_id == Build.id, BuildUnresolvedTag.kind == kind)
            .correlate(Build)
            .exists(),
        ]
    return conditions


def _in_edition(edition: Edition) -> ColumnElement[bool]:
    """Builds declared for `edition`, as record candidates read editions."""
    return Build.version_spec_json.contains({edition.lower(): {}})


def _has_credit(names: tuple[int, ...], accounts: tuple[uuid.UUID, ...], *, unattributed: bool) -> ColumnElement[bool]:
    credit = select(BuildCredit.id).where(BuildCredit.build_id == Build.id)
    if names:
        credit = credit.where(BuildCredit.name_id.in_(names))
    if accounts or unattributed:
        linked = attributed_credits()
        owned = select(linked.c.build_id).where(
            linked.c.build_id == BuildCredit.build_id, linked.c.position == BuildCredit.position
        )
        if unattributed:
            credit = credit.where(~owned.exists())
        if accounts:
            identifiers = creator_public_ids()
            selected = owned.join(identifiers, identifiers.c.creator_id == linked.c.creator_id).where(
                identifiers.c.public_id.in_(accounts)
            )
            credit = credit.where(selected.exists())
    return credit.exists()


async def count_opening_choices(
    session: AsyncSession, rows: Subquery, families: Callable[[Sequence[DoorOpeningFilter]], list[int]]
) -> tuple[OpeningChoice, ...]:
    """The suggested openings for a listing's `rows`, keeping those with builds.

    `rows` has `width`, `height`, `depth`, `flippable` and `build_id` columns, with every
    filter applied except the opening. `families` counts the listed doors of more than one size
    that each opening keeps.
    """
    openings = [DoorOpeningFilter.parse(expression) for expression in SUGGESTED_OPENINGS]
    builds = func.count(rows.c.build_id.distinct())
    counts = (
        await session.execute(
            select(
                *(
                    builds.filter(
                        and_(
                            true(),
                            *door_opening_conditions(
                                opening,
                                rows.c.width,
                                rows.c.height,
                                rows.c.depth,
                                flippable=rows.c.flippable,
                            ),
                        )
                    )
                    for opening in openings
                )
            )
        )
    ).one()
    expandable = await asyncio.to_thread(families, openings)
    totals = [sum(both) for both in zip(counts, expandable, strict=True)]
    return tuple(
        OpeningChoice(opening.expression, total) for opening, total in zip(openings, totals, strict=True) if total
    )


def door_opening_conditions(
    opening: DoorOpeningFilter,
    width: SQLColumnExpression[int | None],
    height: SQLColumnExpression[int | None],
    depth: SQLColumnExpression[int | None],
    *,
    flippable: ColumnElement[bool],
) -> list[ColumnElement[bool]]:
    """SQL conditions keeping the openings `opening` allows; none when it allows everything.

    Where `flippable` holds, an opening also matches with its width and height swapped.
    """
    if opening.is_any:
        return []
    upright = and_(true(), *_opening_set(opening, width, height, depth))
    flipped = and_(flippable, *_opening_set(opening, height, width, depth))
    return [width.is_not(None), height.is_not(None), or_(upright, flipped)]


def _opening_set(
    opening: DoorOpeningFilter,
    width: SQLColumnExpression[int | None],
    height: SQLColumnExpression[int | None],
    depth: SQLColumnExpression[int | None],
) -> Iterator[ColumnElement[bool]]:
    """`OpeningGrid.contains` and `OpeningCondition.contains` as integer arithmetic."""
    # A formula's multiples can pass the 32-bit columns' range.
    axes = tuple(sql_cast(axis, BigInteger) for axis in (width, height, depth))
    if (grid := opening.grid) is not None:
        varying: set[int] = set()
        for step in grid.steps:
            # Filters only step forward, so the pivot's offset counts the steps taken.
            pivot = next(axis for axis, delta in enumerate(step.delta) if delta)
            stride = step.delta[pivot]
            taken = axes[pivot] - grid.origin[pivot]
            yield taken >= 0
            if stride != 1:
                yield taken % stride == 0
            if step.last is not None:
                yield taken <= step.last * stride
            for axis, delta in enumerate(step.delta):
                if delta:
                    varying.add(axis)
                if delta and axis != pivot:
                    yield (axes[axis] - grid.origin[axis]) * stride == taken * delta
        yield from (axes[axis] == grid.origin[axis] for axis in range(3) if axis not in varying)
    for condition in opening.conditions:
        value = sum(
            (
                coefficient
                * reduce(
                    operator.mul,
                    (axis for axis, power in zip(axes, powers, strict=True) for _ in range(power)),
                    literal(1),
                )
                for powers, coefficient in condition.terms
            ),
            literal(0),
        )
        yield value == 0 if condition.sign == 0 else value > 0 if condition.sign > 0 else value < 0


def _has_door_type(types: Sequence[DoorOrientation]) -> ColumnElement[bool]:
    """Whether a door is one of `types`. A trapdoor is also listed under its own orientation."""
    matches = Door.orientation.in_([door_type for door_type in types if door_type != "Trapdoor"])
    return or_(matches, is_trapdoor()) if "Trapdoor" in types else matches


def is_trapdoor() -> ColumnElement[bool]:
    """Whether the door in an enclosing query has the trapdoor restriction."""
    return (
        select(TagAssignment.tag_id)
        .where(TagAssignment.build_id == Door.build_id, TagAssignment.tag_id.in_(TagDefinition.trapdoor_id()))
        .correlate(Door)
        .exists()
    )
