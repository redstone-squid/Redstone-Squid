"""Conservative, reviewable inference changes to an existing build."""

from dataclasses import dataclass, replace
from enum import StrEnum
from uuid import UUID

from whenever import Instant

from squid.core.builds.application.editing import BuildEditPatch
from squid.core.builds.domain import BuildSpec, Dimensions, DoorSpec
from squid.core.builds.models import Build, Door
from squid.core.errors import JSONValue, ValidationError
from squid.core.sentinel import UNSET


class RecalculationProposalStatus(StrEnum):
    """Review state of a proposal; pending ones may still lack a matched build."""

    PENDING = "pending"
    APPLIED = "applied"
    EXPIRED = "expired"


class RecalculationProposalSort(StrEnum):
    """Display order of a proposal listing. `ID` is the order for full traversal."""

    ID = "id"
    OLDEST = "oldest"


@dataclass(frozen=True, slots=True)
class RecalculationProposalFilters:
    statuses: tuple[RecalculationProposalStatus, ...] = ()
    build_ids: tuple[int, ...] = ()


@dataclass(frozen=True, slots=True)
class RecalculationProposal:
    """An inferred candidate and its retained review snapshot, optionally matched to a build."""

    id: UUID
    run_id: UUID
    owner_account_id: int
    requested_by_account_id: int
    source_message_id: int
    spec: BuildSpec
    build_id: int | None
    expected_revision: int | None
    before: dict[str, JSONValue]
    after: dict[str, JSONValue]
    created_at: Instant
    expires_at: Instant
    approved_by_account_id: int | None = None
    applied_revision: int | None = None

    def patch(self, build: Build) -> BuildEditPatch:
        """Build an edit patch without clearing values omitted by inference.

        Nonempty lists replace existing lists. Missing dimensions preserve the
        corresponding build dimension. An inferred expansion document replaces
        the build's document; no inferred document keeps it. A differing
        category is rejected.
        """
        spec = self.spec
        if spec.category is not None and spec.category != build.category:
            message = "The inferred category differs from this build; choose a matching candidate."
            raise ValidationError(message)
        patch = BuildEditPatch(
            dimensions=_fill(spec.dimensions, build.dimensions) if any(spec.dimensions) else UNSET,
            version_spec=spec.version_spec or UNSET,
            credits=list(spec.credits) or UNSET,
            wiring_placement_restrictions=list(spec.wiring_placement_restrictions) or UNSET,
            animated_restrictions=list(spec.animated_restrictions) or UNSET,
            component_restrictions=list(spec.component_restrictions) or UNSET,
            miscellaneous_restrictions=list(spec.miscellaneous_restrictions) or UNSET,
            extra_user_info=spec.description if spec.description is not None else UNSET,
        )
        if not isinstance(build, Door):
            return patch
        door = spec.door or DoorSpec()
        return replace(
            patch,
            door_dimensions=(
                _fill(door.door_dimensions, build.door_dimensions) if any(door.door_dimensions) else UNSET
            ),
            door_type=list(spec.patterns) or UNSET,
            door_orientation_type=door.orientation if door.orientation is not None else UNSET,
            door_expansion=door.parameterization if door.parameterization is not None else UNSET,
            normal_opening_time=door.normal_opening_time if door.normal_opening_time is not None else UNSET,
            normal_closing_time=door.normal_closing_time if door.normal_closing_time is not None else UNSET,
        )


def _fill(inferred: Dimensions, current: Dimensions) -> Dimensions:
    """Inferred dimensions, keeping the current value where inference found none."""
    width, height, depth = (new if new is not None else old for new, old in zip(inferred, current, strict=True))
    return width, height, depth


def recalculation_values(build: Build) -> dict[str, JSONValue]:
    """Select editable facts for a diff, excluding identity and moderation metadata."""
    values: dict[str, JSONValue] = {
        "dimensions": list(build.dimensions),
        "version_spec": build.version_spec,
        "credits": [credit.to_json() for credit in build.credits],
        "description": build.description,
        "wiring_placement_restrictions": list(build.wiring_placement_restrictions),
        "animated_restrictions": list(build.animated_restrictions),
        "component_restrictions": list(build.component_restrictions),
        "miscellaneous_restrictions": list(build.miscellaneous_restrictions),
    }
    if isinstance(build, Door):
        values.update(
            {
                "opening_dimensions": list(build.door_dimensions),
                "orientation": build.orientation,
                "patterns": list(build.patterns),
                "opening_time": build.normal_opening_time,
                "closing_time": build.normal_closing_time,
            }
        )
        # Omitted when absent so proposals saved before this field existed still
        # match their recorded values.
        if build.parameterization is not None:
            values["parameterization"] = build.parameterization.model_dump(mode="json")
    return values
