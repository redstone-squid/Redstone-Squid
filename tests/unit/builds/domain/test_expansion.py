import pytest
from pydantic import ValidationError

from squid.core.builds.application.edit_schema import BuildChanges
from squid.core.builds.application.edit_values import BuildState
from squid.core.builds.domain import BuildCategory, BuildSpec, DoorSpec
from squid.core.builds.domain.expansion import DoorParameterization, ExpansionParameter
from squid.core.builds.models import Build, Door, OtherBuild
from squid.core.errors import ValidationError as SquidValidationError
from tests.support.expansion import expansion_document


def test_document_preserves_source_algebra_and_partial_bounds() -> None:
    document = expansion_document()
    restored = DoorParameterization.model_validate_json(document.model_dump_json())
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
    spec = BuildSpec(category=BuildCategory.DOOR, details=DoorSpec(parameterization=document))
    build = Build.from_spec(BuildSpec.from_json(spec.to_json()))
    assert isinstance(build, Door)
    assert build.parameterization == document
    assert build.door_dimensions == (None, None, None)


def test_expansion_edits_support_omission_replacement_and_clear() -> None:
    document = expansion_document()
    build = Door(parameterization=document)
    build.apply_spec(BuildState.of(build).edited({}).spec)
    assert build.parameterization == document
    changes = BuildChanges.model_validate({"details": {"parameterization": document.model_dump(mode="json")}})
    build.apply_spec(BuildState.of(Door()).edited(changes.document()).spec)
    assert build.parameterization == document
    cleared = BuildChanges.model_validate({"details": {"parameterization": None}})
    build.apply_spec(BuildState.of(build).edited(cleared.document()).spec)
    assert build.parameterization is None
    with pytest.raises(SquidValidationError):
        BuildState.of(OtherBuild()).edited(changes.document())
