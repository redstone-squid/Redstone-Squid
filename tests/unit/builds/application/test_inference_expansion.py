"""Model expansion mistakes stay local to partial, source-grounded facts."""

import pytest

from squid.core.builds.application.inference_expansion import InferredDoorExpansion, InferredExpansionParameter
from squid.core.builds.domain.expansion import ExpansionBuildDimensions, ExpansionEvidence, ExpansionVariant

SOURCES = {10: "3-high expandable door. 40+20x blocks, x=1-14 wide; breaks record at: n=5-14 wide"}


@pytest.mark.parametrize(
    ("minimum", "maximum"),
    [(None, None), (14, 1)],
)
def test_inconsistent_bounds_remain_unknown_while_the_original_domain_survives(
    minimum: int | None,
    maximum: int | None,
) -> None:
    value = InferredDoorExpansion(
        parameters=[InferredExpansionParameter(name="x", minimum=minimum, maximum_kind="finite", maximum=maximum)],
        branches=[
            ExpansionVariant(opening_width="x", opening_height="3", domain="x=1-14 wide", volume="40+20x blocks")
        ],
    )
    document = value.to_domain(SOURCES)
    assert document is not None
    [parameter] = document.parameters
    assert parameter.minimum is None
    assert parameter.maximum is None
    assert parameter.maximum_kind == "unknown"
    assert document.branches[0].domain == "x=1-14 wide"
    assert document.branches[0].volume == "40+20x blocks"


def test_invented_algebra_is_not_accepted_as_a_source_expression() -> None:
    value = InferredDoorExpansion(
        raw_description="40+20x blocks",
        evidence=[ExpansionEvidence(source_message_id=10, text="40+20x blocks")],
        branches=[ExpansionVariant(volume="20*(x+2)", opening_width="invented_parameter")],
        parameters=[InferredExpansionParameter(name="invented_parameter")],
    )
    document = value.to_domain(SOURCES)
    assert document is not None
    assert document.parameters == ()
    assert document.branches == ()
    assert document.raw_description == "40+20x blocks"


def test_a_document_without_grounded_facts_is_not_stored() -> None:
    # A stored document marks the door as a family and hides its sample measurements.
    assert InferredDoorExpansion().to_domain(SOURCES) is None
    labelled = InferredDoorExpansion(branches=[ExpansionVariant(label="main", volume="20*(x+2)")])
    assert labelled.to_domain(SOURCES) is None


def test_reported_physical_dimensions_survive_ingestion_and_editing() -> None:
    variant = ExpansionVariant(
        opening_width="n",
        opening_height="3",
        build_dimensions=ExpansionBuildDimensions(width="(n+1)", height=5, depth=99),
    )
    result = InferredDoorExpansion(branches=[variant]).to_domain({10: "3 high, n wide. Size: (n+1)x5x10"})
    assert result is not None
    [stored] = result.branches
    assert stored.build_dimensions == ExpansionBuildDimensions(width="(n+1)", height=5)
    edited = stored.model_dump(mode="json") | {"opening_height": "4"}
    assert ExpansionVariant.model_validate(edited).build_dimensions == stored.build_dimensions
