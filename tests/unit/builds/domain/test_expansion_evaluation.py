from datetime import UTC, datetime

import pytest
from hypothesis import given
from hypothesis import strategies as st

from squid.core.builds.domain.door_openings import DoorAtOpening, OpeningCheck, SupportedOpenings
from squid.core.builds.domain.expansion import (
    DoorParameterization,
    ExpansionBranch,
    ExpansionParameter,
    ExpansionTiming,
)
from squid.core.builds.domain.expansion_evaluation import (
    NormalizedExpansion,
    PointStatus,
)
from squid.core.builds.domain.opening_filter import DoorOpeningFilter
from squid.core.builds.domain.openings import Opening
from squid.core.records.domain import Candidate, TimingVariant, resolve_fastest, resolve_smallest


def parameter(name: str = "n", /, **changes: object) -> ExpansionParameter:
    return ExpansionParameter.model_validate(
        {
            "name": name,
            "minimum": 1,
            "maximum_kind": "unbounded",
            "initial_steps": [],
            "repeating_steps": [1],
            **changes,
        }
    )


def family(parameters: tuple[ExpansionParameter, ...] | None = None, /, **changes: object) -> DoorParameterization:
    branch = ExpansionBranch.model_validate(
        {"opening_width": "n", "opening_height": "3", "opening_depth": "1", "volume": "40+20n", **changes}
    )
    return DoorParameterization(parameters=parameters if parameters is not None else (parameter(),), branches=(branch,))


def test_an_opening_check_starts_at_a_supported_opening_and_names_the_nearest() -> None:
    door = family((parameter("n", minimum=3, maximum_kind="finite", maximum=9, repeating_steps=[2]),))
    assert OpeningCheck.of(door, None, example=(7, 3, 1)).at == DoorAtOpening((7, 3, 1), supported=True, volume=180)
    assert OpeningCheck.of(door, None, example=(8, 3, 1)).opening == (3, 3, 1)
    assert OpeningCheck.of(door, (6, 3, 1), example=None).nearest == ((5, 3, 1), (7, 3, 1))
    assert OpeningCheck.of(door, (20, 3, 1), example=None).nearest == ((9, 3, 1),)
    endless = family((parameter("n", minimum=3, repeating_steps=[2]),))
    assert OpeningCheck.of(endless, (5000, 4, 1), example=None).nearest == ((4999, 3, 1), (5001, 3, 1))


@given(
    axes=st.tuples(*[st.sampled_from(("a", "b", "a+1", "2*a+1", "3*b+2", "a+b", "3", "7"))] * 2),
    minimum=st.integers(0, 4),
    steps=st.lists(st.integers(1, 3), min_size=1, max_size=2),
    limit=st.sampled_from((None, 9)),
    domain=st.sampled_from((None, "a > 2")),
    expression=st.sampled_from(
        (
            "wide",
            "tall",
            "square",
            "nxn",
            "nx(n+1)",
            "(2n+1)x(3n+2)",
            "6+x4+",
            "5-7x3",
            "7x3",
            "4+x4+, square",
            "nx(2n), tall",
        )
    ),
    flippable=st.booleans(),
)
def test_an_opening_filter_finds_the_doors_a_search_would(
    axes: tuple[str, str],
    minimum: int,
    steps: list[int],
    limit: int | None,
    domain: str | None,
    expression: str,
    flippable: bool,
) -> None:
    limits = {"maximum": limit, "maximum_kind": "unbounded" if limit is None else "finite", "repeating_steps": steps}
    names = sorted({name for name in "ab" if any(name in axis for axis in (*axes, domain or ""))})
    door = family(
        tuple(parameter(name, minimum=minimum, **limits) for name in names),
        opening_width=axes[0],
        opening_height=axes[1],
        domain=domain,
    )
    wanted = DoorOpeningFilter.parse(expression)

    def supports(opening: Opening) -> bool:
        at = DoorAtOpening.from_formulas(door, opening)
        return at is not None and at.supported

    sides = range(1, 25)
    expected = any(
        wanted.contains((width, height, 1), flippable=flippable) and supports((width, height, 1))
        for width in sides
        for height in sides
    )
    found = SupportedOpenings.of(door).first(wanted, flippable=flippable)
    if found is None:
        assert not expected
    else:
        assert supports(found)
        assert wanted.contains(found, flippable=flippable)


@pytest.mark.parametrize(
    ("initial", "steps", "supported"),
    [
        ((), (2,), [2, 4, 6, 8]),
        ((), (1, 2), [2, 3, 5, 6, 8, 9]),
        ((1,), (2,), [2, 3, 5, 7, 9]),
    ],
)
def test_finite_periodic_domains(initial: tuple[int, ...], steps: tuple[int, ...], supported: list[int]) -> None:
    source = family(
        (parameter(minimum=2, maximum_kind="finite", maximum=9, initial_steps=initial, repeating_steps=steps),)
    )
    normalized = NormalizedExpansion.from_source(source)
    assert [
        n for n in range(1, 12) if normalized.evaluate((n, 3, 1)).configurations[0].membership is PointStatus.SUPPORTED
    ] == supported


def test_coupled_mapping_and_noninteger_parameters() -> None:
    source = family((parameter("x"), parameter("y")), opening_width="x+y", opening_height="x-y", volume="x*y")
    normalized = NormalizedExpansion.from_source(source)
    result = normalized.evaluate((8, 2, 1)).configurations[0]
    assert result.parameters == (("x", 5), ("y", 3))
    assert result.volume == 15
    assert normalized.evaluate((7, 2, 1)).configurations[0].membership is PointStatus.OUTSIDE_DOMAIN
    square = NormalizedExpansion.from_source(family(opening_height="n"))
    assert square.evaluate((6, 5, 1)).configurations[0].membership is PointStatus.OUTSIDE_DOMAIN


@pytest.mark.parametrize("opening", [{"opening_width": "n*n"}, {"opening_width": "3"}])
def test_unsupported_or_ambiguous_mapping_is_reported(opening: dict[str, object]) -> None:
    result = NormalizedExpansion.from_source(family(**opening)).evaluate((6, 3, 1)).configurations[0]
    assert result.membership is PointStatus.UNRESOLVED
    assert any(d.code == "ambiguous_mapping" for d in result.diagnostics)


def test_timing_units_variants_unknowns_and_reset_values() -> None:
    timings = (
        ExpansionTiming(method="opening", expression="0.05n", unit="second", variant="a"),
        ExpansionTiming(method="closing", expression="2", unit="redstone_tick", variant="a"),
        ExpansionTiming(method="opening_reset", expression="-2", unit="game_tick", variant="a"),
        ExpansionTiming(method="opening_visible", expression="n", variant="a"),
        ExpansionTiming(method="opening", expression="n+1", unit="game_tick", variant="b"),
    )
    result = NormalizedExpansion.from_source(family(timings=timings)).evaluate((6, 3, 1)).configurations[0]
    assert result.timing_variants == ((6, None, 4, None, -2, None), (7, None, None, None, None, None))
    assert any(d.path.endswith(".unit") for d in result.diagnostics)


def test_point_metrics_compete_with_fixed_doors_using_existing_rules() -> None:
    source = family(timings=(ExpansionTiming(method="opening", expression="n", unit="game_tick"),))
    configuration = NormalizedExpansion.from_source(source).evaluate((6, 3, 1)).configurations[0]
    expanded = Candidate(
        build_id=1,
        completion_at=datetime(2020, 1, 1, tzinfo=UTC),
        fixed_volume=configuration.volume,
        timing_variants=tuple(TimingVariant(values) for values in configuration.timing_variants),
    )
    fixed = Candidate(build_id=2, fixed_volume=170, timing_variants=(TimingVariant((5,)),))
    assert resolve_smallest((expanded, fixed)).holder_ids == (1,)
    assert resolve_fastest((expanded, fixed), ("opening",)).holder_ids == (2,)


@given(st.lists(st.integers(1, 5), max_size=5), st.lists(st.integers(1, 5), min_size=1, max_size=5))
def test_periodic_membership_matches_explicit_small_sequence(initial: list[int], steps: list[int]) -> None:
    supported = {1}
    size = 1
    for step in initial:
        size += step
        supported.add(size)
    repeat = 0
    while size < 80:
        size += steps[repeat % len(steps)]
        repeat += 1
        supported.add(size)
    normalized = NormalizedExpansion.from_source(family((parameter(initial_steps=initial, repeating_steps=steps),)))
    for n in range(1, 80):
        result = normalized.evaluate((n, 3, 1)).configurations[0]
        assert (result.membership is PointStatus.SUPPORTED) == (n in supported)
