"""Recalculation cannot invent missing values or replace protected build metadata."""

from uuid import uuid4

import pytest
from whenever import Instant

from squid.core.builds.domain import BuildCategory, BuildSpec, BuildStatus, DoorSpec
from squid.core.builds.domain.expansion import DoorParameterization
from squid.core.builds.models import Door
from squid.core.errors import ValidationError
from squid.core.submissions.application.recalculation_values import RecalculationProposal, recalculation_values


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
    proposal(spec).patch(build).apply(build)
    assert build.dimensions == (10, 8, 9)
    assert build.door_dimensions == (4, 3, 1)


def test_recalculation_preserves_identity_owner_and_moderation_status() -> None:
    build = Door(id=12, submitter_account_id=7, submission_status=BuildStatus.APPROVED)
    spec = BuildSpec(description="Updated explanation").with_category(BuildCategory.DOOR)
    proposal(spec).patch(build).apply(build)
    assert (build.id, build.submitter_account_id, build.submission_status, build.category) == (
        12,
        7,
        BuildStatus.APPROVED,
        BuildCategory.DOOR,
    )
    assert build.description == "Updated explanation"
    assert "submission_status" not in recalculation_values(build)


def test_inferred_category_change_requires_a_different_target() -> None:
    with pytest.raises(ValidationError, match="category"):
        proposal(BuildSpec().with_category(BuildCategory.EXTENDER)).patch(Door())


def test_inferred_expansion_replaces_the_document_and_its_absence_keeps_it() -> None:
    document = DoorParameterization(raw_description="n x 3 expandable")
    build = Door(id=12)
    assert "parameterization" not in recalculation_values(build)
    proposal(BuildSpec(category=BuildCategory.DOOR, details=DoorSpec(parameterization=document))).patch(build).apply(
        build
    )
    assert build.parameterization == document
    assert recalculation_values(build)["parameterization"] == document.model_dump(mode="json")
    proposal(BuildSpec(description="note").with_category(BuildCategory.DOOR)).patch(build).apply(build)
    assert build.parameterization == document
