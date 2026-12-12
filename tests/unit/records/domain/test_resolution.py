from datetime import UTC, datetime

from squid.core.records.domain.models import (
    DOOR_TIMING_METHODS,
    EXTENDER_TIMING_METHODS,
    Candidate,
    CandidateGap,
    RecordFact,
    TimingVariant,
)
from squid.core.records.domain.resolution import (
    reduce_timing_variants,
    resolve_fastest,
    resolve_fastest_smallest,
    resolve_first,
    resolve_smallest,
)

EARLY = datetime(2020, 1, 1, tzinfo=UTC)
LATE = datetime(2021, 1, 1, tzinfo=UTC)


def test_smallest_awards_volume_tie_to_earliest_completion_and_ties_the_rest() -> None:
    result = resolve_smallest(
        (
            Candidate(build_id=1, fixed_volume=20, completion_at=LATE),
            Candidate(build_id=2, fixed_volume=20, completion_at=EARLY),
            Candidate(build_id=3, fixed_volume=21, completion_at=EARLY),
        )
    )

    assert result.holder_ids == (2,)
    assert result.tied_ids == (1,)
    assert result.gaps == ()


def test_smallest_preserves_exact_co_holders() -> None:
    result = resolve_smallest(
        (
            Candidate(build_id=2, fixed_volume=20, completion_at=EARLY),
            Candidate(build_id=1, fixed_volume=20, completion_at=EARLY),
        )
    )

    assert result
    assert result.holder_ids == (1, 2)


def test_first_selects_the_earliest_known_completion() -> None:
    result = resolve_first(
        (
            Candidate(build_id=1, completion_at=LATE),
            Candidate(build_id=2),
            Candidate(build_id=3, completion_at=EARLY),
        )
    )

    assert result
    assert result.holder_ids == (3,)
    assert result.tied_ids == ()
    assert result.gaps == ()


def test_fastest_stops_before_missing_lower_priority_data_when_decisive() -> None:
    result = resolve_fastest(
        (
            Candidate(build_id=1, timing_variants=(TimingVariant((4, None)),)),
            Candidate(build_id=2, timing_variants=(TimingVariant((5, 1)),)),
        ),
        DOOR_TIMING_METHODS,
    )

    assert result
    assert result.holder_ids == (1,)


def test_fastest_uses_extender_method_order() -> None:
    result = resolve_fastest(
        (
            Candidate(build_id=1, timing_variants=(TimingVariant((4, 5, 0, 0)),)),
            Candidate(build_id=2, timing_variants=(TimingVariant((5, 1, 0, 0)),)),
        ),
        EXTENDER_TIMING_METHODS,
    )

    assert result.holder_ids == (1,)


def test_fastest_smallest_uses_speed_within_the_minimum_volume_pool() -> None:
    result = resolve_fastest_smallest(
        (
            Candidate(build_id=1, fixed_volume=10, timing_variants=(TimingVariant((5,)),)),
            Candidate(build_id=2, fixed_volume=10, timing_variants=(TimingVariant((4,)),)),
            Candidate(build_id=3, fixed_volume=11, timing_variants=(TimingVariant((3,)),)),
        ),
        ("opening",),
    )

    assert result.holder_ids == (2,)


def test_reduce_timing_variants_selects_lexicographically_slowest_behavior() -> None:
    reduction = reduce_timing_variants(
        (
            TimingVariant((4, 8, 1)),
            TimingVariant((5, 2, 1)),
            TimingVariant((5, 3, 0)),
        )
    )

    assert reduction.timing == TimingVariant((5, 3, 0))
    assert reduction.missing_index is None


def test_depth_contender_with_unknown_completion_can_still_win_a_volume_tie() -> None:
    contender = Candidate(2, minimum_volume=7)
    result = resolve_smallest([Candidate(1, EARLY, 7), contender])
    assert result.gaps == (CandidateGap(2, RecordFact.COMPLETION_AT), CandidateGap(2, RecordFact.FIXED_VOLUME))
    assert not resolve_smallest([contender])
