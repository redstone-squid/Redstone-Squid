"""Region membership must agree with the concrete smallest-record resolver."""

from dataclasses import replace
from datetime import datetime

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from squid.core.builds.domain.expansion_math import ExpressionParser
from squid.core.records.domain.models import Candidate
from squid.core.records.domain.regions.widths import (
    IntegerProgression,
    RegionAnalysisStatus,
    SmallestRegionCandidate,
    smallest_record_regions,
)
from squid.core.records.domain.resolution import resolve_smallest

PARSER = ExpressionParser(("n",))


def candidate(
    id: int, expression: str | None, *domains: IntegerProgression, completion_at: datetime | None = None
) -> SmallestRegionCandidate:
    return SmallestRegionCandidate(
        id,
        id,
        domains or (IntegerProgression(),),
        PARSER.formula(expression) if expression is not None else None,
        completion_at,
    )


def test_disconnected_unbounded_winning_ranges() -> None:
    result = smallest_record_regions(
        [
            candidate(1, "n^3+1000"),
            candidate(2, "n^3+1000+(n-5)(n-9)(n-15)"),
        ]
    )
    assert result.status is RegionAnalysisStatus.EXACT
    assert [r.domain for r in result.regions if r.resolution.holder_ids == (1,)] == [
        IntegerProgression(6, 8),
        IntegerProgression(16),
    ]
    assert [r.domain for r in result.regions if r.resolution.holder_ids == (1, 2)] == [
        IntegerProgression(5, 5),
        IntegerProgression(9, 9),
        IntegerProgression(15, 15),
    ]


def test_floor_ceiling_crossover_includes_ties_and_witnesses() -> None:
    candidates = [candidate(1, "10ceil(n/2)"), candidate(2, "6n")]
    result = smallest_record_regions(candidates)
    assert result.status is RegionAnalysisStatus.EXACT
    for n in (*range(1, 100), 10**12):
        regions = [r for r in result.regions if r.domain.contains(n)]
        assert len(regions) == 1
        expected = resolve_smallest(
            [
                Candidate(c.configuration_id, fixed_volume=int(c.volume.evaluate((n,))))
                for c in candidates
                if c.volume is not None
            ]
        )
        assert regions[0].resolution == expected


def test_unknown_domain_is_not_a_no_candidate_claim() -> None:
    result = smallest_record_regions([candidate(1, "n"), replace(candidate(2, "1"), membership_known=False)])
    assert result.status is RegionAnalysisStatus.UNSUPPORTED
    assert result.regions == ()
    assert result.diagnostic is not None


@given(
    st.lists(
        st.tuples(
            st.integers(-4, 4),
            st.integers(-5, 5),
            st.integers(-8, 8),
            st.integers(1, 4),
            st.integers(1, 10),
        ),
        min_size=1,
        max_size=5,
    )
)
@settings(max_examples=100)
def test_generated_regions_match_every_concrete_point(facts: list[tuple[int, int, int, int, int]]) -> None:
    sources = [
        candidate(i + 1, f"{a}n^2+{b}n+{c}", IntegerProgression(start, 50, period, start % period))
        for i, (a, b, c, period, start) in enumerate(facts)
    ]
    result = smallest_record_regions(sources, maximum=60)
    assert result.status is RegionAnalysisStatus.EXACT
    for n in range(1, 61):
        active = []
        for source in sources:
            assert source.volume is not None
            volume = source.volume.evaluate((n,))
            if volume > 0 and volume.denominator == 1 and any(domain.contains(n) for domain in source.domain):
                active.append(Candidate(source.configuration_id, fixed_volume=volume.numerator))
        expected = resolve_smallest(active)
        matching = [r for r in result.regions if r.domain.contains(n)]
        assert len(matching) == 1
        assert matching[0].resolution == expected


@pytest.mark.parametrize(
    "sources",
    [
        [candidate(1, "n", IntegerProgression(1, None, 11, 0)), candidate(2, "n", IntegerProgression(1, None, 13, 0))],
        [candidate(1, "n", *(IntegerProgression(i, i) for i in range(1, 130)))],
        [candidate(1, "n", IntegerProgression(2**257))],
    ],
)
def test_domain_complexity_limits_are_explicit(sources: list[SmallestRegionCandidate]) -> None:
    result = smallest_record_regions(sources)
    assert result.status is RegionAnalysisStatus.LIMIT_EXCEEDED
    assert result.regions == ()
