"""Conservative, reviewable inference changes to an existing build."""

from dataclasses import dataclass, replace
from enum import StrEnum
from typing import Any
from uuid import UUID

from whenever import Instant

from squid.core.builds.application.edit_values import BuildState
from squid.core.builds.domain import BuildSpec, Dimensions, UnresolvedTags
from squid.core.builds.domain.measurements import UNKNOWN_DIMENSIONS
from squid.core.builds.domain.timing import ENTRANCE_MOVEMENTS, ENTRANCE_TIMINGS, TimingConvention
from squid.core.builds.models import Build
from squid.core.errors import JSONValue, ValidationError


@dataclass(frozen=True, slots=True)
class CorrectionSource:
    content: str | None
    link: str | None
    build_ids: tuple[int, ...]


class RecalculationProposalStatus(StrEnum):
    """Review state of a proposal; pending ones may still lack a matched build."""

    PENDING = "pending"
    APPLIED = "applied"
    EXPIRED = "expired"


class RecalculationProposalSort(StrEnum):
    """Display order of a proposal listing. `ID` is the order for full traversal."""

    ID = "id"
    DECIDED = "decided"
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
    applied_at: Instant | None = None

    def status_at(self, now: Instant) -> RecalculationProposalStatus:
        if self.applied_revision is not None:
            return RecalculationProposalStatus.APPLIED
        return RecalculationProposalStatus.EXPIRED if self.expires_at <= now else RecalculationProposalStatus.PENDING

    def applied_to(self, build: Build) -> BuildState:
        """The build's state with what inference found, never clearing what it did not find.

        Nonempty lists replace the build's lists, and with them the unresolved names of the same
        kind. Missing dimensions keep the build's. A found door orientation, expansion document,
        or timing replaces the build's. A differing category is rejected.
        """
        found = self.spec
        if found.category is not None and found.category != build.category:
            message = "The inferred category differs from this build; choose a matching candidate."
            raise ValidationError(message)
        state = BuildState.of(build)
        current = state.spec
        stated = found.with_door_type("Door").restrictions if found.door is not None else found.restrictions
        restrictions: dict[str, Any] = {
            name: tuple(stated[name] or values) for name, values in current.restrictions.items()
        }
        compatibility, unresolved_versions = current.version_spec, current.unresolved_versions
        if found.version_spec is not None and any(entry.include for entry in found.version_spec.editions.values()):
            compatibility, unresolved_versions = found.version_spec, found.unresolved_versions
        spec = replace(
            current,
            dimensions=_fill(found.dimensions, current.dimensions),
            dimensions_approximate=(
                found.dimensions_approximate
                or (current.dimensions_approximate and any(side is None for side in found.dimensions))
                if found.dimensions != UNKNOWN_DIMENSIONS
                else current.dimensions_approximate
            ),
            reported_volume=_found(found.reported_volume, current.reported_volume),
            reported_volume_approximate=(
                found.reported_volume_approximate
                if found.reported_volume is not None
                else current.reported_volume_approximate
            ),
            version_spec=compatibility,
            unresolved_versions=unresolved_versions,
            credits=found.credits or current.credits,
            description=found.description if found.description is not None else current.description,
            unresolved=UnresolvedTags(
                restrictions=tuple(pair for pair in current.unresolved.restrictions if not found.restrictions[pair[0]]),
                patterns=current.unresolved.patterns,
            ),
            **restrictions,
        )
        if (entrance := current.entrance) is not None and (inferred := found.entrance) is not None:
            old_expansion = current.door.parameterization if current.door is not None else None
            new_expansion = found.door.parameterization if found.door is not None else None
            convention = current.timing_convention
            if new_expansion is not None or (
                old_expansion is None and not any(getattr(entrance, name) is not None for name in ENTRANCE_MOVEMENTS)
            ):
                convention = found.timing_convention
            timings: dict[str, Any] = {}
            for name in ENTRANCE_TIMINGS:
                value = getattr(inferred, name)
                if value is not None:
                    if name in ENTRANCE_MOVEMENTS:
                        value = TimingConvention.convert_ticks(value, found.timing_convention, convention)
                    timings[name] = value
                    timings[f"{name}_approximate"] = getattr(inferred, f"{name}_approximate")
                elif name in ENTRANCE_MOVEMENTS and convention != current.timing_convention:
                    timings[name] = TimingConvention.convert_ticks(
                        getattr(entrance, name), current.timing_convention, convention
                    )
            spec = replace(
                spec,
                timing_convention=convention,
                details=replace(
                    entrance, door_dimensions=_fill(inferred.door_dimensions, entrance.door_dimensions), **timings
                ),
            )
        if (door := spec.door) is not None:
            inferred_door = found.door
            orientation = inferred_door.orientation if inferred_door else door.orientation
            # Other restrictions found replace the build's, but a trapdoor stays one unless its orientation changes.
            trapdoor = found.has_trapdoor_restriction or (
                current.has_trapdoor_restriction and orientation == door.orientation
            )
            spec = replace(
                spec.with_door_type("Trapdoor" if trapdoor else orientation),
                patterns=found.patterns or current.patterns,
                unresolved=replace(spec.unresolved, patterns=() if found.patterns else current.unresolved.patterns),
                details=replace(
                    door,
                    orientation=orientation,
                    parameterization=_found(inferred_door.parameterization, door.parameterization)
                    if inferred_door
                    else door.parameterization,
                ),
            )
        return replace(state, spec=spec)


def _fill(inferred: Dimensions, current: Dimensions) -> Dimensions:
    """Inferred dimensions, keeping the current value where inference found none."""
    width, height, depth = (new if new is not None else old for new, old in zip(inferred, current, strict=True))
    return width, height, depth


def _found[T](inferred: T | None, current: T | None) -> T | None:
    return inferred if inferred is not None else current
