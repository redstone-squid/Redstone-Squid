"""Match families to existing concrete categories without enumerating their domains."""

from dataclasses import replace

from squid.core.builds.domain.expansion_evaluation import (
    PointStatus,
)
from squid.core.records.application.candidates import CandidateBuild
from squid.core.records.application.doors.live import DoorRecordLookup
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
                "pattern_ids": shape.pattern_ids,
                "restriction_ids": identity.restriction_ids,
                "restriction_values": identity.restriction_values,
                "criterion": criterion,
                "version_id": version_id,
            }
        )
    except ValueError:
        return None


def family_at_category(source: CandidateBuild, identity: CategoryIdentity) -> CandidateBuild | None:
    """Give a family the category's size if it competes there, or return None.

    It competes when its orientation and pattern set match and some variant supports the opening
    or leaves it unresolved. Sample measurements never become ranking evidence.
    """
    query = door_category_lookup(identity)
    if (
        query is None
        or source.door is None
        or source.door.orientation != query.orientation
        or frozenset(f.id for f in source.types) != query.pattern_ids
    ):
        return None
    if not any(
        c.membership in (PointStatus.SUPPORTED, PointStatus.UNRESOLVED) for c in source.configurations_at(query.opening)
    ):
        return None
    assert isinstance(identity.shape, DoorShape)
    size = identity.shape.size
    return replace(source, door=replace(source.door, size=size))
