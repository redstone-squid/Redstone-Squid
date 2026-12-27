"""Regional publications must agree with exact records throughout their coverage."""

from dataclasses import replace
from itertools import product

import pytest

from squid.core.builds.domain.expansion import (
    DoorParameterization,
    ExpansionBranch,
    ExpansionCompletion,
    ExpansionEvidence,
    ExpansionParameter,
)
from squid.core.builds.domain.expansion_evaluation import NormalizedExpansion
from squid.core.builds.domain.openings import Opening
from squid.core.records.application.candidates import CandidateBuild
from squid.core.records.application.doors.live import DoorRecordLookup, evaluate_door_record
from squid.core.records.application.doors.opening_regions import (
    DoorRegionResult,
    analyze_door_regions,
    analyze_door_span,
)
from squid.core.records.domain.regions.spans import OpeningSpan, SpanShape
from squid.core.records.domain.regions.widths import RegionAnalysisStatus, RegionLimits
from tests.unit.records.application.test_live import NOW, fixed


def family(
    id: int,
    names: tuple[str, ...],
    axes: tuple[str, str, str],
    volume: str,
    *,
    maximum: int | None = None,
    minimum: int = 1,
    domain: str | None = None,
) -> CandidateBuild:
    return replace(
        fixed(id),
        parameterization=DoorParameterization(
            parameters=tuple(
                ExpansionParameter(
                    name=name,
                    minimum=minimum,
                    maximum=maximum,
                    maximum_kind="finite" if maximum is not None else "unbounded",
                    initial_steps=(),
                    repeating_steps=(1,),
                )
                for name in names
            ),
            branches=(
                ExpansionBranch(
                    opening_width=axes[0], opening_height=axes[1], opening_depth=axes[2], volume=volume, domain=domain
                ),
            ),
        ),
    )


def compare(sources: tuple[CandidateBuild, ...], openings: list[Opening]) -> DoorRegionResult:
    result = analyze_door_regions(sources)
    assert result.status is RegionAnalysisStatus.EXACT, result.diagnostic
    assert DoorRegionResult.model_validate_json(result.model_dump_json()) == result
    for opening in openings:
        exact = evaluate_door_record(
            DoorRecordLookup(opening=opening),
            tuple(s for s in sources if s.parameterization is not None or s.door_opening == opening),
            evaluated_at=NOW,
        )
        pieces = [r for r in result.regions if r.contains(opening)]
        if not exact.resolution:
            assert pieces == []
            continue
        assert len(pieces) == 1, opening
        assert pieces[0].resolution == exact.resolution, opening
        assert pieces[0].configurations == tuple(
            (exact.configurations[i].build_id, exact.configurations[i].branch_index)
            for i in exact.holder_configuration_ids
        )
    return result


@pytest.mark.parametrize("maximum", [20, None])
def test_coupled_diagonal_interrupted_by_a_fixed_door(maximum: int | None) -> None:
    diagonal = family(1, ("n",), ("n", "n", "2"), "10n", minimum=3, maximum=maximum)
    exception = replace(fixed(2, volume=1), door_opening=(8, 8, 2))
    result = compare((diagonal, exception), [(n, n, 2) for n in range(1, 24)] + [(8, 9, 2), (8, 8, 1)])
    assert len(result.regions) == 3


@pytest.mark.parametrize("maximum", [5, None])
def test_independent_xyz_with_a_curved_boundary_ties_and_point_exception(maximum: int | None) -> None:
    xyz = ("x", "y", "z")
    a = family(1, xyz, xyz, "x*y+1", maximum=maximum)
    b = family(2, xyz, xyz, "z+1", maximum=maximum)
    fixed_door = replace(fixed(3, volume=1), door_opening=(2, 2, 4))
    result = compare((a, b, fixed_door), list(product(range(1, 7), range(1, 7), range(1, 7))))
    if maximum is None:
        assert any(r.conditions for r in result.regions)


def test_unbounded_independent_grids_with_shifted_bounds_and_domain_predicate() -> None:
    xyz = ("x", "y", "z")
    a = family(1, xyz, xyz, "x+3")
    b = family(2, xyz, xyz, "2x", minimum=2, domain="z >= 3")
    compare((a, b), [*product(range(1, 6), range(1, 6), range(1, 6)), (100000, 3000, 9000)])


def test_unbounded_plane_with_a_diagonal_competitor() -> None:
    plane = family(1, ("x", "y"), ("x", "y", "2"), "50")
    diagonal = family(2, ("n",), ("n", "n", "2"), "5n")
    compare((plane, diagonal), [(x, y, 2) for x, y in product(range(1, 14), repeat=2)])


@pytest.mark.parametrize(
    "vague",
    [
        {"maximum_kind": "unknown"},
        {"minimum": None},
        {"initial_steps": None},
        {"initial_steps": (1, 2), "repeating_steps": None},
        {"maximum_kind": "finite", "maximum": 5, "initial_steps": (1, 9), "repeating_steps": None},
    ],
)
def test_unclear_growth_competes_only_where_its_source_settles_it(vague: dict[str, object]) -> None:
    known = family(1, ("n",), ("n", "3", "1"), "10n", minimum=2)
    unclear = family(2, ("n",), ("n", "3", "1"), "n", minimum=3)
    assert unclear.parameterization is not None
    (parameter,) = unclear.parameterization.parameters
    document = unclear.parameterization.model_copy(update={"parameters": (parameter.model_copy(update=vague),)})
    result = compare((known, replace(unclear, parameterization=document)), [(n, 3, 1) for n in range(1, 20)])
    assert result.unsettled_build_ids == (2,)


@pytest.mark.parametrize(("axes", "domain"), [(("n", "3", "m"), None), (("n", "3", "1"), "n is odd")])
def test_unusable_formulas_leave_the_rest_of_the_category(axes: tuple[str, str, str], domain: str | None) -> None:
    known = family(1, ("n",), ("n", "3", "1"), "10n")
    result = compare((known, family(2, ("n",), axes, "n", domain=domain)), [(n, 3, 1) for n in range(1, 9)])
    assert result.unsettled_build_ids == (2,)


def test_solver_limits_do_not_name_a_wrong_winner() -> None:
    simple = family(1, ("x", "y"), ("x", "y", "1"), "10x+10y")
    curved = family(2, ("x", "y"), ("x", "y", "x*y"), "x+y")
    assert analyze_door_regions((simple, curved)).status is RegionAnalysisStatus.UNSUPPORTED


def test_dated_configuration_breaks_xyz_tie_only_at_demonstrated_opening() -> None:
    xyz = ("x", "y", "z")
    a, b = (family(i, xyz, xyz, "x+y+z") for i in (1, 2))
    assert a.parameterization is not None
    branch = a.parameterization.branches[0]
    date = ExpansionCompletion(
        opening=(2, 3, 4), completed_at=NOW, evidence=ExpansionEvidence(source_message_id=9, text="Completed at 2x3x4")
    )
    a = replace(
        a,
        parameterization=a.parameterization.model_copy(
            update={"branches": (branch.model_copy(update={"completions": (date,)}),)}
        ),
    )
    result = compare((a, b), [(2, 3, 4), (3, 3, 4), (5, 6, 7)])
    dated, undated = result.at((2, 3, 4)), result.at((3, 3, 4))
    assert dated is not None
    assert dated.holder_ids == (1,)
    assert undated is not None
    assert undated.holder_ids == (1, 2)


def test_bounds_are_enforced_across_finite_and_symbolic_work() -> None:
    xyz = ("x", "y", "z")
    result = analyze_door_regions(
        (family(1, xyz, xyz, "x+y+z"), family(2, xyz, xyz, "x+y+z", maximum=4)),
        limits=RegionLimits(arithmetic_steps=100),
    )
    assert result.status is RegionAnalysisStatus.LIMIT_EXCEEDED
    assert not result.regions


def test_invalid_legacy_fixed_opening_returns_diagnostic() -> None:
    result = analyze_door_regions((replace(fixed(), door_opening=(-1, 3, 1)),))
    assert result.status is RegionAnalysisStatus.LIMIT_EXCEEDED
    assert result.diagnostic is not None


def test_span_compares_only_its_own_openings_and_joins_split_widths() -> None:
    """A volume rounded per pair of widths is solved as odd and even widths, but reads as one range."""
    grower = family(1, ("n",), ("n", "3", "1"), "20ceil(n/2)", minimum=2)
    plane = family(2, ("w", "h"), ("w", "h", "1"), "9w+h+30")
    small = replace(fixed(3, volume=1), door_opening=(9, 3, 1))
    elsewhere = replace(fixed(4, volume=1), door_opening=(9, 4, 1))
    # The complete comparison can't handle this door, but it has no 3 high opening.
    curved = family(5, ("x", "y"), ("x", "y", "x*y+1"), "x+y")
    result = analyze_door_span(
        (grower, plane, small, elsewhere, curved), OpeningSpan(shape=SpanShape.HEIGHT, size=3, depth=1)
    )
    assert result.status is RegionAnalysisStatus.EXACT, result.diagnostic
    for width in range(1, 60):
        volumes = {2: 9 * width + 33} | ({1: 20 * -(-width // 2)} if width > 1 else {}) | ({3: 1} if width == 9 else {})
        region = result.at((width, 3, 1))
        assert region is not None
        assert region.holder_ids == tuple(sorted(id_ for id_, v in volumes.items() if v == min(volumes.values())))
    assert result.at((9, 4, 1)) is None
    assert result.regions[-1].domain.steps[0].last is None


@pytest.mark.parametrize(
    ("axes", "span"),
    [
        (("2n+1", "3", "1"), "3 high"),
        (("4", "n", "2"), "4 wide 2 deep"),
        (("n+m", "n+m", "1"), "n \N{MULTIPLICATION SIGN} n"),
        (("n", "m", "1"), "w \N{MULTIPLICATION SIGN} h"),
        (("n", "n+1", "1"), None),
        (("n", "3", "m"), None),
    ],
)
def test_span_describes_what_an_opening_formula_keeps_fixed(axes: tuple[str, str, str], span: str | None) -> None:
    source = family(1, ("n", "m"), axes, "1").parameterization
    assert source is not None
    found = OpeningSpan.from_branch(NormalizedExpansion.from_source(source).branches[0])
    assert (found and found.title_size) == span
