from dataclasses import replace
from datetime import UTC, datetime

from hypothesis import given
from hypothesis import strategies as st

from squid.core.records.domain.credit import BuildCredit
from squid.core.records.domain.frontier import reconstruct_frontier_history, resolve_frontier
from squid.core.records.domain.models import Candidate, CandidateGap, ConfigurationCandidate, RecordFact, TimingVariant
from squid.core.records.domain.resolution import resolve_fastest_smallest, resolve_smallest_fastest

METHODS = ("opening", "closing")


def entrant(id: int, volume: int | None, *timings: int | None, year: int | None = 2020) -> Candidate:
    return Candidate(id, datetime(year, 1, 1, tzinfo=UTC) if year else None, volume, (TimingVariant(timings),))


def test_history_closes_only_points_displaced_by_a_new_performance() -> None:
    candidates = [
        entrant(1, 80, 12, 0),
        entrant(2, 90, 9, 0),
        entrant(3, 100, 10, 0),
        entrant(4, 120, 8, 0),
        entrant(5, 160, 6, 0),
        entrant(6, 85, 8, 0, year=2021),
        entrant(7, 85, 8, 0, year=2022),
    ]
    frontier = resolve_frontier(candidates, METHODS)
    assert [(p.volume, p.holder_ids, p.tied_ids) for p in frontier.points] == [
        (80, (1,), ()),
        (85, (6,), (7,)),
        (160, (5,), ()),
    ]
    history = reconstruct_frontier_history(candidates, METHODS)
    assert [(period.build_ids, period.held_until) for period in history] == [
        ((1,), None),
        ((2,), candidates[5].completion_at),
        ((4,), candidates[5].completion_at),
        ((5,), None),
        ((6,), None),
    ]


def test_branch_credit_is_collapsed_per_performance() -> None:
    candidates = [entrant(1, 6, 3, 2), entrant(2, 6, 3, 2, year=2021), entrant(3, 10, 2, 2)]
    configurations = [
        ConfigurationCandidate(9, c.completion_at, c.fixed_volume, c.timing_variants, configuration_id=c.build_id)
        for c in candidates
    ]
    result = BuildCredit(configurations).frontier(resolve_frontier(configurations, METHODS))
    assert [point.holder_ids for point in result.points] == [(9,), (9,)]
    assert all(not point.tied_ids for point in result.points)
    assert result.as_record().holder_ids == (9,)


def test_missing_evidence_only_marks_comparisons_it_can_affect() -> None:
    candidates = [
        entrant(1, 10, 3, None),
        entrant(2, 10, 3, 5),
        entrant(3, 15, 5, None),
        replace(entrant(4, 10, 1, 1), fixed_volume=None, minimum_volume=12),
        replace(entrant(5, 10, 4, 1), fixed_volume=None, minimum_volume=12),
        entrant(6, 1, None),
        entrant(7, 10, 3, 5, year=None),
    ]
    result = resolve_frontier(candidates, METHODS)
    assert result.as_record().holder_ids == (2, 4, 6)
    assert result.gaps == (
        CandidateGap(1, RecordFact.CLOSING),
        CandidateGap(4, RecordFact.FIXED_VOLUME),
        CandidateGap(6, RecordFact.OPENING),
        CandidateGap(7, RecordFact.COMPLETION_AT),
    )


def test_unknown_measurements_only_earn_endpoints_that_beat_measured_performances() -> None:
    initial = [
        entrant(1, 5, None),
        entrant(2, 8, 4, 1),
        entrant(3, None, 2, 1),
        entrant(4, 6, None),
        entrant(5, None, 4, 1),
        entrant(6, None, None),
    ]
    assert [(p.volume, p.timings, p.holder_ids) for p in resolve_frontier(initial, METHODS).points] == [
        (5, (None, None), (1,)),
        (8, (4, 1), (2,)),
        (None, (2, 1), (3,)),
    ]

    measured = [entrant(7, 5, 6, 1, year=2021), entrant(8, 10, 2, 1, year=2021)]
    candidates = initial + measured
    assert [p.holder_ids for p in resolve_frontier(candidates, METHODS).points] == [(7,), (2,), (8,)]
    assert [
        (p.performance and p.performance.volume, p.build_ids, p.held_until)
        for p in reconstruct_frontier_history(candidates, METHODS)
    ] == [
        (5, (1,), measured[0].completion_at),
        (8, (2,), None),
        (None, (3,), measured[1].completion_at),
        (5, (7,), None),
        (10, (8,), None),
    ]


def test_door_configuration_uses_its_slowest_possible_timing() -> None:
    candidates = [
        replace(entrant(1, 10, 1, 1), timing_variants=(TimingVariant((2, 8)), TimingVariant((4, -1)))),
        entrant(2, 10, 4, 0),
        entrant(3, 11, 3, 6),
    ]
    assert [(p.timings, p.holder_ids) for p in resolve_frontier(candidates, METHODS).points] == [
        ((4, -1), (1,)),
        ((3, 6), (3,)),
    ]


@given(
    st.lists(
        st.tuples(st.integers(1, 8), st.integers(1, 6), st.integers(-2, 4), st.integers(2019, 2021)),
        min_size=1,
        max_size=25,
    )
)
def test_sweep_matches_each_volume_budget_and_history_replay(measurements: list[tuple[int, int, int, int]]) -> None:
    candidates = [
        entrant(i, volume, time, secondary, year=year) for i, (volume, time, secondary, year) in enumerate(measurements)
    ]
    result = resolve_frontier(candidates, METHODS)
    assert resolve_frontier(reversed(candidates), METHODS) == result
    assert result.points[0].holder_ids == resolve_fastest_smallest(candidates, METHODS).holder_ids
    assert result.points[-1].holder_ids == resolve_smallest_fastest(candidates, METHODS).holder_ids
    expected = []
    for budget in sorted({v for v, _, _, _ in measurements}):
        affordable = [c for c in candidates if c.fixed_volume is not None and c.fixed_volume <= budget]
        winner = resolve_smallest_fastest(affordable, METHODS)
        if not expected or winner.holder_ids != expected[-1]:
            expected.append(winner.holder_ids)
    assert [p.holder_ids for p in result.points] == expected
    periods = reconstruct_frontier_history(candidates, METHODS)
    for year in {year for _, _, _, year in measurements}:
        date = datetime(year, 1, 1, tzinfo=UTC)
        dated = [c for c in candidates if c.completion_at is not None and c.completion_at <= date]
        current = resolve_frontier(dated, METHODS)
        assert sorted(
            (p.performance and p.performance.volume, p.build_ids)
            for p in periods
            if p.held_from <= date and (p.held_until is None or date < p.held_until)
        ) == [(p.volume, p.holder_ids) for p in current.points]
