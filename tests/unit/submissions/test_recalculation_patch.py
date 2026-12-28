"""Recalculation cannot invent missing values or replace protected build metadata."""

from uuid import uuid4

import pytest
from whenever import Instant

from squid.core.builds.application.edit_values import BuildState
from squid.core.builds.domain import BuildCategory, BuildSpec, BuildStatus, DoorSpec
from squid.core.builds.domain.expansion import DoorParameterization
from squid.core.builds.domain.tags import UnresolvedTags
from squid.core.builds.domain.timing import TimingConvention
from squid.core.builds.models import BuildUnresolvedTag, Door
from squid.core.errors import ValidationError
from squid.core.submissions.application.recalculation_values import RecalculationProposal


def proposal(spec: BuildSpec) -> RecalculationProposal:
    now = Instant.now()
    return RecalculationProposal(uuid4(), uuid4(), 1, 1, 10, spec, None, None, {}, {}, now, now)


def test_missing_inferred_dimensions_preserve_existing_values() -> None:
    build = Door(id=12, width=7, height=8, depth=9, door_width=2, door_height=3, door_depth=1)
    spec = BuildSpec(
        category=BuildCategory.DOOR,
        dimensions=(10, None, None),
        details=DoorSpec(door_dimensions=(4, None, None)),
    )
    build.apply_spec(proposal(spec).applied_to(build).spec)
    assert build.dimensions == (10, 8, 9)
    assert build.door_dimensions == (4, 3, 1)


def test_partial_recalculation_keeps_opening_and_closing_in_one_convention() -> None:
    build = Door(id=12, timing_convention=TimingConvention.OLDEST, normal_opening_time=10)
    inferred = BuildSpec(
        category=BuildCategory.DOOR,
        timing_convention=TimingConvention.MID,
        details=DoorSpec(normal_closing_time=12, closing_reset_time=2),
    )
    updated = proposal(inferred).applied_to(build).spec

    assert updated.timing_convention is TimingConvention.OLDEST
    assert updated.door is not None
    assert (updated.door.normal_opening_time, updated.door.normal_closing_time, updated.door.closing_reset_time) == (
        10,
        9,
        2,
    )


def test_recalculation_preserves_identity_owner_and_moderation_status() -> None:
    build = Door(id=12, submitter_account_id=7, submission_status=BuildStatus.APPROVED)
    spec = BuildSpec(description="Updated explanation").with_category(BuildCategory.DOOR)
    build.apply_spec(proposal(spec).applied_to(build).spec)
    assert (build.id, build.submitter_account_id, build.submission_status, build.category) == (
        12,
        7,
        BuildStatus.APPROVED,
        BuildCategory.DOOR,
    )
    assert build.description == "Updated explanation"
    assert "submission_status" not in BuildState.of(build).document()


def test_inferred_category_change_requires_a_different_target() -> None:
    with pytest.raises(ValidationError, match="category"):
        proposal(BuildSpec().with_category(BuildCategory.EXTENDER)).applied_to(Door())


def test_inferred_expansion_replaces_the_document_and_its_absence_keeps_it() -> None:
    document = DoorParameterization(raw_description="n x 3 expandable")
    build = Door(id=12)
    found = proposal(BuildSpec(category=BuildCategory.DOOR, details=DoorSpec(parameterization=document)))
    build.apply_spec(found.applied_to(build).spec)
    assert build.parameterization == document
    noted = proposal(BuildSpec(description="note").with_category(BuildCategory.DOOR))
    build.apply_spec(noted.applied_to(build).spec)
    assert build.parameterization == document


def test_found_restrictions_replace_unresolved_names_of_their_kind() -> None:
    build = Door(
        id=12,
        component_restrictions=["Observerless"],
        unresolved_tags=BuildUnresolvedTag.from_names(
            UnresolvedTags(restrictions=(("component_restrictions", "Odd"), ("animated_restrictions", "Smooth")))
        ),
    )
    spec = BuildSpec(component_restrictions=("Seamless",)).with_category(BuildCategory.DOOR)
    edited = proposal(spec).applied_to(build).spec
    assert edited.component_restrictions == ("Seamless",)
    assert edited.unresolved.restrictions == (("animated_restrictions", "Smooth"),)
