import pytest
from pydantic import ValidationError

from squid.core.builds.domain.expandable_size import (
    AdjustableAxis,
    FixedAxis,
    FormulaAxis,
    VariedAxis,
    read_axis,
    with_axis,
)
from squid.core.builds.domain.expansion import (
    DoorParameterization,
    ExpansionBranch,
    ExpansionEvidence,
    ExpansionParameter,
)
from squid.core.builds.domain.expansion_evaluation import NormalizedExpansion, PointStatus

WIDTH = AdjustableAxis(parameter="w", minimum=3, maximum_kind="unbounded", step=1)


def test_an_adjustable_axis_starts_a_document_and_reads_back() -> None:
    expansion = with_axis(None, "width", WIDTH)

    assert expansion is not None
    assert read_axis(expansion, "width") == WIDTH
    assert read_axis(expansion, "height") == FixedAxis(None)


def test_an_adjustable_axis_fixes_the_unstated_axes_at_the_measured_size() -> None:
    expansion = with_axis(None, "width", WIDTH, (5, 4, 2))

    assert expansion is not None
    assert read_axis(expansion, "height") == FixedAxis(4)
    assert read_axis(expansion, "depth") == FixedAxis(2)
    assert NormalizedExpansion.from_source(expansion).review((5, 4, 2)).sample is PointStatus.SUPPORTED


def test_fixing_the_last_adjustable_axis_clears_the_document() -> None:
    expansion = with_axis(with_axis(None, "width", WIDTH), "height", FixedAxis(4))

    assert with_axis(expansion, "width", FixedAxis(5)) is None


def test_editing_an_axis_keeps_facts_the_editor_does_not_show() -> None:
    evidence = ExpansionEvidence(source_message_id=1, text="Covers 3x3+")
    source = DoorParameterization(
        raw_description="Covers 3x3+",
        parameters=(ExpansionParameter(name="m", meaning="opening width", maximum_kind="unbounded"),),
        branches=(ExpansionBranch(opening_width="m", opening_height="6", volume="(m+2)*6*3", evidence=(evidence,)),),
        evidence=(evidence,),
    )

    edited = with_axis(source, "width", AdjustableAxis(parameter="ignored", minimum=3, maximum_kind="unbounded"))

    assert edited is not None
    assert edited.raw_description == source.raw_description
    assert edited.evidence == source.evidence
    assert edited.branches[0].volume == "(m+2)*6*3"
    assert edited.branches[0].evidence == (evidence,)
    assert edited.parameters[0].name == "m"
    assert edited.parameters[0].meaning == "opening width"
    assert edited.parameters[0].minimum == 3


def test_a_parameter_still_named_by_a_formula_survives_fixing_its_axis() -> None:
    source = DoorParameterization(
        parameters=(ExpansionParameter(name="n", minimum=1, initial_steps=(), repeating_steps=(1,)),),
        branches=(ExpansionBranch(opening_width="n", opening_height="3", volume="40+20n"),),
    )

    edited = with_axis(source, "width", FixedAxis(4))

    assert edited is not None
    assert [parameter.name for parameter in edited.parameters] == ["n"]
    assert edited.branches[0].opening_width == "4"


def test_axes_that_need_a_formula_or_differ_by_variant_are_reported_as_such() -> None:
    source = DoorParameterization(
        parameters=(ExpansionParameter(name="n", minimum=2, initial_steps=(1,), repeating_steps=(2,)),),
        branches=(
            ExpansionBranch(opening_width="2n+1", opening_height="n", opening_depth="2"),
            ExpansionBranch(opening_width="2n+1", opening_height="n+1", opening_depth="2"),
        ),
    )

    assert read_axis(source, "width") == FormulaAxis("2n+1")
    assert read_axis(source, "height") == VariedAxis()
    assert read_axis(source, "depth") == FixedAxis(2)


def test_a_new_parameter_does_not_take_a_name_already_in_use() -> None:
    source = DoorParameterization(
        parameters=(ExpansionParameter(name="w"),),
        branches=(ExpansionBranch(opening_width="w+1", opening_height="3", volume="w*9"),),
    )

    edited = with_axis(source, "height", AdjustableAxis(parameter="w", minimum=3, maximum_kind="unknown"))

    assert edited is not None
    assert edited.branches[0].opening_height == "w2"
    assert [parameter.name for parameter in edited.parameters] == ["w", "w2"]


@pytest.mark.parametrize(
    "changes",
    [
        {"maximum_kind": "finite"},
        {"minimum": 5, "maximum_kind": "finite", "maximum": 3},
        {"minimum": 3, "maximum_kind": "finite", "maximum": 8, "step": 2},
        {"parameter": "2w"},
    ],
)
def test_adjustable_axes_reject_ranges_that_cannot_be_built(changes: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        AdjustableAxis.model_validate({"parameter": "w", **changes})


def test_review_checks_the_measured_opening_against_the_range() -> None:
    expansion = with_axis(with_axis(None, "width", WIDTH), "height", FixedAxis(4))
    assert expansion is not None
    normalized = NormalizedExpansion.from_source(expansion)

    covered = normalized.review((5, 4, None))

    assert covered.sample is PointStatus.SUPPORTED
    assert covered.title == "4 high"
    assert normalized.review((2, 4, None)).sample is PointStatus.OUTSIDE_DOMAIN
    assert normalized.review((None, 4, None)).sample is None


def test_review_reports_formulas_squid_cannot_calculate_but_not_absent_optional_facts() -> None:
    expansion = DoorParameterization(
        parameters=(
            ExpansionParameter(name="n", minimum=1, maximum_kind="unbounded", initial_steps=(), repeating_steps=(1,)),
        ),
        branches=(ExpansionBranch(opening_width="n", opening_height="3", domain="n is odd"),),
    )

    review = NormalizedExpansion.from_source(expansion).review((3, 3, None))

    assert [(issue.path, issue.code) for issue in review.diagnostics] == [("branches[0].domain", "unsupported")]


@pytest.mark.parametrize(
    "parameter",
    [
        ExpansionParameter(name="\N{GREEK SMALL LETTER ALPHA}"),
        ExpansionParameter(name="n", maximum_kind="finite", maximum=0),
        ExpansionParameter(name="n", minimum=1, maximum_kind="finite", maximum=4, repeating_steps=(2,)),
    ],
)
def test_source_ranges_outside_the_simple_editor_remain_formulas(parameter: ExpansionParameter) -> None:
    source = DoorParameterization(parameters=(parameter,), branches=(ExpansionBranch(opening_width=parameter.name),))

    assert read_axis(source, "width") == FormulaAxis(parameter.name)


@pytest.mark.parametrize("formula", ["²", "9" * 5000, "2n+1"])
def test_editing_an_axis_keeps_unresolved_formulas_on_other_axes(formula: str) -> None:
    source = DoorParameterization(branches=(ExpansionBranch(opening_height=formula),))

    edited = with_axis(source, "width", FixedAxis(3))

    assert edited is not None
    assert read_axis(edited, "height") == FormulaAxis(formula)


def test_fixing_an_axis_keeps_parameters_awaiting_formulas_and_record_claims() -> None:
    source = DoorParameterization(
        parameters=(ExpansionParameter(name="n"), ExpansionParameter(name="m")),
        branches=(ExpansionBranch(opening_width="n", claimed_record_domain="n > 5"),),
    )

    edited = with_axis(source, "width", FixedAxis(4))

    assert edited is not None
    assert edited.parameters == source.parameters
