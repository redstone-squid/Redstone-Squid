import pytest
from pydantic import ValidationError

from squid.core.builds.application.edit_schema import BuildChanges
from squid.core.builds.application.edit_values import BuildState
from squid.core.builds.domain import BuildSpec, DoorSpec
from squid.core.builds.domain.door_form import ExpandableDoor
from squid.core.builds.domain.expansion import (
    ExpansionEvidence,
    ExpansionFormulas,
    ExpansionParameter,
    ExpansionVariant,
)
from squid.core.builds.domain.models import BuildKind
from squid.core.builds.models import Build, Door, OtherBuild
from squid.core.errors import ValidationError as SquidValidationError
from tests.support.expansion import expansion_document


def test_document_preserves_source_algebra_and_partial_bounds() -> None:
    document = expansion_document()
    restored = ExpansionFormulas.model_validate_json(document.model_dump_json())
    assert restored == document
    assert restored.parameters[0].maximum_kind == "unbounded"
    assert restored.parameters[1].maximum == 14
    assert restored.parameters[2].maximum_kind == "unknown"
    assert restored.branches[1].volume == "ceil(3x/2) + 8"


@pytest.mark.parametrize(
    "values",
    [
        {"maximum_kind": "finite"},
        {"maximum": 8},
        {"minimum": 9, "maximum_kind": "finite", "maximum": 8},
        {"repeating_steps": []},
        {"repeating_steps": [0]},
        {"repeating_steps": [True]},
    ],
)
def test_invalid_structured_domain_is_rejected(values: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        ExpansionParameter.model_validate({"name": "n", **values})


def test_stored_spec_and_built_door_keep_expansion() -> None:
    document = expansion_document()
    spec = BuildSpec(category=BuildKind.DOOR, details=DoorSpec(parameterization=document))
    build = Build.from_spec(BuildSpec.from_json(spec.to_json()))
    assert isinstance(build, Door)
    assert build.form == ExpandableDoor(document)


def test_expansion_edits_support_omission_replacement_and_clear() -> None:
    document = expansion_document()
    build = Door(scaling=ExpandableDoor(document))
    build.apply_spec(BuildState.of(build).edited({}).spec)
    assert build.formulas == document
    changes = BuildChanges.model_validate({"details": {"parameterization": document.model_dump(mode="json")}})
    build.apply_spec(BuildState.of(Door()).edited(changes.document()).spec)
    assert build.formulas == document
    cleared = BuildChanges.model_validate({"details": {"parameterization": None}})
    build.apply_spec(BuildState.of(build).edited(cleared.document()).spec)
    assert build.formulas is None
    with pytest.raises(SquidValidationError):
        BuildState.of(OtherBuild()).edited(changes.document())


def test_variation_preserves_formulas_and_legacy_size_without_copying_claims() -> None:
    document = expansion_document()
    legacy = ExpansionVariant(
        volume="3x4x5", completion_time="2021", evidence=(ExpansionEvidence(source_message_id=14, text="Size: 3x4x5"),)
    )
    document = document.model_copy(update={"branches": (*document.branches, legacy)})
    variation = document.for_variation()
    assert not variation.evidence
    assert variation.raw_description is None
    assert variation.parameters == document.parameters
    assert variation.branches[0].claimed_record_domain is None
    assert variation.branches[0].volume == document.branches[0].volume
    assert variation.branches[0].timings == document.branches[0].timings
    copied = variation.branches[-1]
    assert not copied.evidence
    assert copied.completion_time is None
    assert copied.build_dimensions == legacy.reported_build_dimensions() is not None
    assert copied.volume is None
