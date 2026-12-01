"""Match families to existing concrete categories without enumerating their domains."""

from dataclasses import replace

from pydantic import ValidationError

from squid.core.builds.domain.expansion_evaluation import (
    NormalizedExpansion,
    PointStatus,
)
from squid.core.records.application.live import DoorRecordLookup
from squid.core.records.application.models import CandidateBuild
from squid.core.records.domain import RecordCriterion
from squid.core.records.domain.categories import CategoryIdentity, DoorShape


def door_category_lookup(
    identity: CategoryIdentity, *, criterion: RecordCriterion = RecordCriterion.SMALLEST, version_id: int | None = None
) -> DoorRecordLookup | None:
    shape = identity.shape
    if not isinstance(shape, DoorShape) or shape.opening is None:
        return None
    try:
        return DoorRecordLookup.model_validate(
            {
                "opening": shape.opening,
                "edition": identity.edition,
                "orientation": shape.orientation,
                "type_ids": shape.type_ids,
                "restriction_ids": identity.restriction_ids,
                "restriction_values": identity.restriction_values,
                "criterion": criterion,
                "version_id": version_id,
            }
        )
    except ValueError, ValidationError:
        return None


def family_at_category(
    source: CandidateBuild, identity: CategoryIdentity, *, competing_only: bool = False
) -> CandidateBuild | None:
    """Give a family the category's size if its orientation and pattern set match.

    Sample measurements never become ranking evidence. With competing_only, a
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
    if competing_only and source.parameterization is not None:
        point = NormalizedExpansion.from_source(source.parameterization).evaluate(query.opening)
        if not any(c.status in (PointStatus.SUPPORTED, PointStatus.UNRESOLVED) for c in point.configurations):
            return None
    assert isinstance(identity.shape, DoorShape)
    size = identity.shape.size
    return replace(source, door=replace(source.door, size=size))
