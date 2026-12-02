"""Predicates shared by authoritative catalogue listings and indexed build search."""

from typing import Any

from sqlalchemy import ColumnElement, Select, SQLColumnExpression, func, select

from squid.core.accounts.infrastructure.attribution import attributed_credits, public_account_ids
from squid.core.builds.domain import BuildCategory, BuildListFilters, BuildStatus, DoorOpeningFilter, OpeningShape
from squid.core.builds.models import Build, BuildCompatibleVersion, BuildCredit, Entrance
from squid.core.tags.models import TagAssignment, TagDefinition, TagRelation, TagSlug


def filter_build_listing[S: Select[Any]](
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
    for category in filters.categories:
        statement = statement.where(Build.category == category)
    for version_id in filters.version_ids:
        statement = statement.where(
            select(BuildCompatibleVersion.build_id)
            .where(BuildCompatibleVersion.build_id == Build.id, BuildCompatibleVersion.version_id == version_id)
            .exists()
        )
    for creator_name_id in filters.creator_name_ids:
        statement = statement.where(
            select(BuildCredit.id)
            .where(
                BuildCredit.build_id == Build.id,
                BuildCredit.alias_id == creator_name_id,
            )
            .exists()
        )
    for public_account_id in filters.public_account_ids:
        linked = attributed_credits()
        identifiers = public_account_ids()
        statement = statement.where(
            select(linked.c.build_id)
            .select_from(linked)
            .join(identifiers, identifiers.c.account_id == linked.c.account_id)
            .where(
                linked.c.build_id == Build.id,
                identifiers.c.public_id == public_account_id,
            )
            .exists()
        )
    entrance = Entrance.__table__.c
    if conditions := door_opening_conditions(
        filters.door_opening, entrance.door_width, entrance.door_height, func.coalesce(entrance.door_depth, 1)
    ):
        statement = statement.where(
            Build.category == BuildCategory.DOOR,
            select(entrance.build_id).where(entrance.build_id == Build.id, *conditions).exists(),
        )
    requested_tags = [select(TagDefinition.id).where(TagDefinition.id == tag_id) for tag_id in filters.tag_ids]
    requested_tags.extend(
        select(TagDefinition.id).join(TagSlug, TagSlug.tag_id == TagDefinition.id).where(TagSlug.slug == slug)
        for slug in filters.tag_slugs
    )
    for requested in requested_tags:
        statement = statement.where(
            select(TagAssignment.tag_id)
            .where(TagAssignment.build_id == Build.id, TagAssignment.tag_id.in_(TagRelation.subtype_ids(requested)))
            .exists()
        )
    return statement


def door_opening_conditions(
    opening: DoorOpeningFilter,
    width: SQLColumnExpression[int | None],
    height: SQLColumnExpression[int | None],
    depth: SQLColumnExpression[int | None],
) -> list[ColumnElement[bool]]:
    """SQL conditions keeping the openings `opening` allows; none when it allows everything."""
    columns = {"width": width, "height": height, "depth": depth}
    conditions: list[ColumnElement[bool]] = []
    for axis, low, high in opening.bounds():
        if low is not None:
            conditions.append(columns[axis] >= low)
        if high is not None:
            conditions.append(columns[axis] <= high)
    match opening.shape:
        case OpeningShape.SQUARE:
            conditions.append(width == height)
        case OpeningShape.WIDE:
            conditions.append(width > height)
        case OpeningShape.TALL:
            conditions.append(width < height)
        case None:
            pass
    if conditions:
        conditions += [width.is_not(None), height.is_not(None)]
    return conditions
