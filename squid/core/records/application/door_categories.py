"""Match families to existing concrete categories without enumerating their domains."""

from dataclasses import replace
from functools import lru_cache

from pydantic import ValidationError

from squid.core.builds.domain.expansion import DoorExpansion
from squid.core.builds.domain.expansion_evaluation import (
    NormalizedExpansion,
    PointStatus,
)
from squid.core.records.application.live import DoorRecordLookup
from squid.core.records.application.models import CandidateBuild
from squid.core.records.domain import BuildKind, RecordCriterion
from squid.core.records.domain.categories import CategoryIdentity


def door_category_lookup(
    identity: CategoryIdentity, *, criterion: RecordCriterion = RecordCriterion.SMALLEST, version_id: int | None = None
) -> DoorRecordLookup | None:
    if identity.kind is not BuildKind.DOOR:
        return None
    try:
        kind, size, types, orientation = identity.base_key.split("|")
        if kind != "door" or not types.startswith("t[") or not types.endswith("]"):
            return None
        axes = tuple(int(axis) for axis in size.split("x"))
        if len(axes) == 2:
            axes = (*axes, 1)
        return DoorRecordLookup.model_validate(
            {
                "opening": axes,
                "edition": identity.edition,
                "orientation": orientation,
                "type_ids": tuple(int(value) for value in types[2:-1].split(",") if value),
                "restriction_ids": identity.restriction_ids,
                "restriction_values": identity.restriction_values,
                "criterion": criterion,
                "version_id": version_id,
            }
        )
    except ValueError, ValidationError:
        return None


# A rebuild tests each family against every observed opening size.
@lru_cache(maxsize=1024)
def _normalized(expansion: DoorExpansion) -> NormalizedExpansion:
    return NormalizedExpansion.from_source(expansion)


def family_at_category(
    source: CandidateBuild, identity: CategoryIdentity, *, competing_only: bool = False
) -> CandidateBuild | None:
    """Give a family the category's size if its orientation and pattern set match.

    Sample measurements never become competition facts. With competing_only, a
    family is also left out unless some branch is supported or unresolved at the
    category's opening. Published categories use this so that a family proven
    absent from a size neither creates that category nor changes how it is
    computed. Live lookups keep such families to show why they do not compete.
    """
    query = door_category_lookup(identity)
    if (
        query is None
        or source.door is None
        or source.door.orientation != query.orientation
        or frozenset(f.id for f in source.types) != query.type_ids
    ):
        return None
    if competing_only and source.expansion is not None:
        point = _normalized(source.expansion).evaluate(query.opening)  # pyright: ignore[reportArgumentType]
        # The frozen Pydantic expansion model generates a hash at runtime.
        if not any(c.status in (PointStatus.SUPPORTED, PointStatus.UNRESOLVED) for c in point.configurations):
            return None
    size = identity.base_key.split("|")[1]
    return replace(source, door=replace(source.door, size=size))
