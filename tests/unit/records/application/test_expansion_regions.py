"""Stored source documents produce the same results along a line of openings and at each point."""

from collections.abc import Sequence
from datetime import UTC, datetime

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from squid.core.builds.domain.expansion import (
    DoorParameterization,
    ExpansionBranch,
    ExpansionParameter,
)
from squid.core.records.application.candidates import CandidateBuild
from squid.core.records.application.doors.lines import DoorLineAnalysis, analyze_door_line
from squid.core.records.application.doors.live import DoorRecordLookup, evaluate_door_record
from squid.core.records.domain import BuildKind, Candidate
from squid.core.records.domain.regions.openings import OpeningLine
from squid.core.records.domain.regions.widths import DEFAULT_REGION_LIMITS, RegionAnalysisStatus

NOW = datetime(2026, 1, 1, tzinfo=UTC)


def analyze_widths(
    sources: Sequence[CandidateBuild], *, height: int = 3, depth: int = 1, maximum: int | None = None
) -> DoorLineAnalysis:
    return analyze_door_line(sources, OpeningLine((0, height, depth), (1, 0, 0)), 1, maximum, DEFAULT_REGION_LIMITS)


def parameter(name: str = "n", *, steps: tuple[int, ...] = (1,), initial: tuple[int, ...] = ()) -> ExpansionParameter:
    return ExpansionParameter(
        name=name, minimum=1, maximum_kind="unbounded", initial_steps=initial, repeating_steps=steps
    )


def family(
    *branches: ExpansionBranch,
    parameters: tuple[ExpansionParameter, ...] | None = None,
    build_id: int = 1,
) -> CandidateBuild:
    return CandidateBuild(
        kind=BuildKind.DOOR,
        candidate=Candidate(build_id, NOW, 1),
        version_ids=frozenset(),
        restrictions=(),
        types=(),
        parameterization=DoorParameterization(
            parameters=parameters or (parameter(),), branches=branches or (branch(),)
        ),
    )


def branch(
    *, width: str = "n", height: str = "3", depth: str = "1", volume: str = "10n", domain: str | None = None
) -> ExpansionBranch:
    return ExpansionBranch(
        opening_width=width, opening_height=height, opening_depth=depth, volume=volume, domain=domain
    )


def fixed(width: int, *, height: int = 3, depth: int = 1, volume: int = 1) -> CandidateBuild:
    return CandidateBuild(
        kind=BuildKind.DOOR,
        candidate=Candidate(10, NOW, volume),
        version_ids=frozenset(),
        restrictions=(),
        types=(),
        door_opening=(width, height, depth),
    )


def assert_points(
    sources: Sequence[CandidateBuild],
    result: DoorLineAnalysis,
    *,
    height: int = 3,
    depth: int = 1,
    widths: Sequence[int] = range(1, 50),
) -> None:
    assert result.analysis.status is RegionAnalysisStatus.EXACT, result.analysis.diagnostic
    for width in widths:
        regions = [region for region in result.analysis.regions if region.domain.contains(width)]
        assert len(regions) == 1
        active = [
            source
            for source in sources
            if source.parameterization is not None or source.door_opening == (width, height, depth)
        ]
        expected = evaluate_door_record(DoorRecordLookup(opening=(width, height, depth)), active, evaluated_at=NOW)
        assert regions[0].resolution == expected.resolution


def test_stored_formulas_and_fixed_exceptions() -> None:
    sources = [family(branch(volume="ceil(3n/2)+20")), fixed(9999)]
    result = analyze_widths(sources, height=3)
    assert_points(sources, result, widths=[1, 2, 3, 9998, 9999, 10000])
    assert [(c.build_id, c.branch_index) for c in result.configurations] == [(1, 0), (10, None)]


def test_xyz_family_becomes_a_width_slice() -> None:
    sources = [
        family(
            branch(width="x", height="y", depth="z", volume="(x+3)(y+3)(z+1)"),
            parameters=tuple(parameter(name) for name in ("x", "y", "z")),
        ),
        fixed(6, height=4, depth=2),
    ]
    assert_points(sources, analyze_widths(sources, height=4, depth=2), height=4, depth=2)


@pytest.mark.parametrize(
    ("width", "height", "volume"),
    [
        ("2n+1", "3", "ceil(3n/2)+10"),
        ("n", "n", "n^2+10"),
        ("ceil(n/2)", "n", "n+10"),
        ("n/2", "3", "ceil(n/3)+10"),
    ],
)
def test_module_counts_and_coupled_or_rounded_openings(width: str, height: str, volume: str) -> None:
    sources = [family(branch(width=width, height=height, volume=volume))]
    assert_points(sources, analyze_widths(sources, height=3))


def test_incomplete_domain_blocks_only_queries_that_reach_unknown_sizes() -> None:
    p = parameter().model_copy(update={"maximum_kind": "unknown"})
    sources = [family(parameters=(p,))]
    result = analyze_widths(sources, height=3)
    assert result.analysis.status is RegionAnalysisStatus.UNSUPPORTED
    assert result.analysis.regions == ()
    assert "width 2" in (result.analysis.diagnostic or "")
    result = analyze_widths(sources, height=3, maximum=1)
    assert_points(sources, result, widths=[1])


def test_alternative_branches_keep_their_identity() -> None:
    sources = [family(branch(volume="n+10"), branch(volume="2n+1", domain="n%2=0"))]
    result = analyze_widths(sources, height=3)
    assert_points(sources, result)
    assert [(c.id, c.branch_index) for c in result.configurations] == [(0, 0), (1, 1)]


@given(st.integers(1, 5), st.integers(-3, 4), st.lists(st.integers(1, 3), min_size=1, max_size=3))
@settings(max_examples=25)
def test_generated_module_mappings_and_progressions(scale: int, offset: int, steps: list[int]) -> None:
    sources = [
        family(
            branch(width=f"{scale}n+({offset})", volume="ceil(3n/2)+10"), parameters=(parameter(steps=tuple(steps)),)
        )
    ]
    result = analyze_widths(sources, height=3, maximum=40)
    assert_points(sources, result, widths=range(1, 41))
