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
    ExpansionParameter,
)
from squid.core.builds.domain.expansion_evaluation import NormalizedExpansion, PointStatus

WIDTH = AdjustableAxis(parameter="w", minimum=3, maximum_kind="unbounded", step=1)


def test_an_adjustable_axis_starts_a_document_and_reads_back() -> None:
    expansion = with_axis(None, "width", WIDTH)

    assert expansion is not None
    assert read_axis(expansion, "width") == WIDTH
    assert read_axis(expansion, "height") == FixedAxis(None)


def test_fixing_the_last_adjustable_axis_clears_the_document() -> None:
    expansion = with_axis(with_axis(None, "width", WIDTH), "height", FixedAxis(4))

    assert with_axis(expansion, "width", FixedAxis(5)) is None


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


def test_review_checks_the_measured_opening_against_the_range() -> None:
    expansion = with_axis(with_axis(None, "width", WIDTH), "height", FixedAxis(4))
    assert expansion is not None
    normalized = NormalizedExpansion.from_source(expansion)

    covered = normalized.review((5, 4, None))

    assert covered.sample is PointStatus.SUPPORTED
    assert covered.title == "4 high"
    assert normalized.review((2, 4, None)).sample is PointStatus.OUTSIDE_DOMAIN
    assert normalized.review((None, 4, None)).sample is None
