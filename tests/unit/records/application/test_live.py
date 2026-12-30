"""Concrete family configurations compete without merging alternative metrics."""

from dataclasses import replace
from datetime import UTC, datetime

import pytest

from squid.core.builds.domain.expansion import (
    ExpansionCompletion,
    ExpansionEvidence,
    ExpansionFormulas,
    ExpansionParameter,
    ExpansionTiming,
    ExpansionVariant,
)
from squid.core.builds.domain.expansion_evaluation import PointStatus
from squid.core.builds.domain.models import BuildKind
from squid.core.records.application.candidates import CandidateBuild
from squid.core.records.application.doors.live import DoorComparison, DoorRecordLookup, evaluate_door_record
from squid.core.records.application.history import DoorHolderHistory
from squid.core.records.domain import Candidate, RecordCriterion, TimingVariant

NOW = datetime(2026, 1, 1, tzinfo=UTC)


def fixed(build_id: int = 1, *, volume: int = 100, opening_time: int = 10) -> CandidateBuild:
    return CandidateBuild(
        kind=BuildKind.DOOR,
        candidate=Candidate(build_id, NOW, volume, (TimingVariant((opening_time, 0, 0, 0, 0, 0)),)),
        version_ids=frozenset(),
        restrictions=(),
        types=(),
        door_opening=(6, 3, 1),
    )


def variant(volume: str = "10n", opening_time: str = "n") -> ExpansionVariant:
    return ExpansionVariant(
        opening_width="n",
        opening_height="3",
        opening_depth="1",
        volume=volume,
        timings=tuple(
            ExpansionTiming(method=method, expression=opening_time if method == "opening" else "0", unit="game_tick")
            for method in ("opening", "opening_visible", "closing", "closing_visible", "opening_reset", "closing_reset")
        ),
    )


def family(*variants: ExpansionVariant, parameter: ExpansionParameter | None = None) -> CandidateBuild:
    return replace(
        fixed(2, volume=1, opening_time=1),
        formulas=ExpansionFormulas(
            parameters=(
                parameter
                or ExpansionParameter(
                    name="n",
                    minimum=1,
                    maximum_kind="unbounded",
                    initial_steps=(),
                    repeating_steps=(1,),
                ),
            ),
            branches=variants or (variant(),),
        ),
    )


def lookup(
    *sources: CandidateBuild, title: RecordCriterion = RecordCriterion.SMALLEST, width: int = 6
) -> DoorComparison:
    return evaluate_door_record(DoorRecordLookup(opening=(width, 3, 1), criterion=title), sources, evaluated_at=NOW)


def test_only_measured_fixed_opening_contributes() -> None:
    result = lookup(fixed(), replace(fixed(3), door_opening=None), family(), width=7)
    assert [(c.id, c.build_id) for c in result.configurations] == [(0, 2)]


@pytest.mark.parametrize("title", [RecordCriterion.SMALLEST, RecordCriterion.FASTEST])
def test_family_competes_in_fixed_size_category(title: RecordCriterion) -> None:
    result = lookup(fixed(), family(), title=title)
    assert result.ranking.holder_ids == (2,)
    assert result.holder_configuration_ids == (1,)
    configuration = result.configurations[1]
    assert configuration.parameters == (("n", 6),)
    assert configuration.volume == 60
    assert configuration.timing_variants[0][0] == 6
    assert configuration.completion_at is None


def test_undated_tie_loses_to_dated_build_and_is_reported() -> None:
    result = lookup(fixed(volume=60), family())
    assert result.ranking
    assert result.ranking.holder_ids == (1,)
    assert [(gap.build_id, gap.field) for gap in result.ranking.gaps] == [(2, "completion_at")]


def test_changing_winning_configurations_keeps_the_builds_holder_period_open() -> None:
    def dated(volume: str, year: int) -> ExpansionVariant:
        completion = ExpansionCompletion(
            opening=(6, 3, 1),
            completed_at=NOW.replace(year=year),
            evidence=ExpansionEvidence(source_message_id=42, text="6x3 completed"),
        )
        return variant(volume).model_copy(update={"completions": (completion,)})

    result = lookup(family(dated("30", 2024), dated("10", 2025), dated("10", 2025)))
    assert result.holder_configuration_ids == (1, 2)
    assert result.ranking.holder_ids == (2,)
    (period,) = DoorHolderHistory.reconstruct(result).periods
    assert (period.build_ids, period.configuration_ids) == ((2,), (0,))
    assert period.held_from == NOW.replace(year=2024)
    assert period.held_until is None


def test_unknown_membership_alone_cannot_claim_record() -> None:
    source = family(parameter=ExpansionParameter(name="n", minimum=1, initial_steps=(), repeating_steps=(1,)))
    result = lookup(source)
    assert not result.ranking
    assert result.ranking.holder_ids == ()
    assert result.configurations[0].membership is PointStatus.UNRESOLVED


def test_unknown_primary_metric_preserves_existing_exclusion_rule() -> None:
    result = lookup(fixed(), family(variant(volume="unsupported(n)")))
    assert result.ranking.holder_ids == (1,)
    assert result.configurations[1].volume is None
    assert result.configurations[1].diagnostics


def test_frontier_credit_follows_each_familys_supported_openings() -> None:
    def ranged(build_id: int, start: int, end: int) -> CandidateBuild:
        parameter = ExpansionParameter(
            name="n", minimum=start, maximum=end, maximum_kind="finite", initial_steps=(), repeating_steps=(1,)
        )
        source = family(variant("10n", "4"), parameter=parameter)
        return replace(source, candidate=replace(source.candidate, build_id=build_id))

    families = (ranged(1, 3, 8), ranged(2, 6, 12))
    for width, holders in ((3, (1,)), (5, (1,)), (6, (1, 2)), (8, (1, 2)), (9, (2,)), (12, (2,))):
        result = lookup(*families, title=RecordCriterion.FRONTIER, width=width)
        assert result.frontier_configurations is not None
        (point,) = result.frontier_configurations.points
        assert point.volume == 10 * width
        assert result.ranking.holder_ids == holders
        assert tuple(result.configurations[i].build_id for i in point.holder_ids) == holders
