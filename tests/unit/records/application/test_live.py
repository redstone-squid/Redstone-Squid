"""Concrete family configurations compete without merging alternative metrics."""

from dataclasses import replace
from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from squid.core.builds.domain.expansion import (
    DoorParameterization,
    ExpansionBranch,
    ExpansionCompletion,
    ExpansionEvidence,
    ExpansionParameter,
    ExpansionTiming,
)
from squid.core.builds.domain.expansion_evaluation import PointStatus
from squid.core.builds.domain.timing import TimingConvention
from squid.core.door_ranges.application.analysis import analyze_door_widths
from squid.core.records.application.candidates import CandidateBuild
from squid.core.records.application.doors.live import DoorRecordLookup, LiveDoorRecord, evaluate_door_record
from squid.core.records.application.history import DoorHolderHistory
from squid.core.records.domain import BuildKind, Candidate, RecordCriterion, TimingVariant
from squid.core.records.domain.credit import BuildCredit
from squid.core.records.domain.door_evidence import DoorRecordEvidence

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


def branch(volume: str = "10n", opening_time: str = "n") -> ExpansionBranch:
    return ExpansionBranch(
        opening_width="n",
        opening_height="3",
        opening_depth="1",
        volume=volume,
        timings=tuple(
            ExpansionTiming(method=method, expression=opening_time if method == "opening" else "0", unit="game_tick")
            for method in ("opening", "opening_visible", "closing", "closing_visible", "opening_reset", "closing_reset")
        ),
    )


def family(*branches: ExpansionBranch, parameter: ExpansionParameter | None = None) -> CandidateBuild:
    return replace(
        fixed(2, volume=1, opening_time=1),
        parameterization=DoorParameterization(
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
            branches=branches or (branch(),),
        ),
    )


def lookup(
    *sources: CandidateBuild, title: RecordCriterion = RecordCriterion.SMALLEST, width: int = 6
) -> LiveDoorRecord:
    return evaluate_door_record(DoorRecordLookup(opening=(width, 3, 1), criterion=title), sources, evaluated_at=NOW)


def test_only_measured_fixed_opening_contributes() -> None:
    result = lookup(fixed(), replace(fixed(3), door_opening=None), family(), width=7)
    assert [(c.id, c.build_id) for c in result.configurations] == [(0, 2)]


@pytest.mark.parametrize("title", [RecordCriterion.SMALLEST, RecordCriterion.FASTEST])
def test_family_competes_in_fixed_size_category(title: RecordCriterion) -> None:
    result = lookup(fixed(), family(), title=title)
    assert result.resolution.holder_ids == (2,)
    assert result.holder_configuration_ids == (1,)
    configuration = result.configurations[1]
    assert configuration.parameters == (("n", 6),)
    assert configuration.volume == 60
    assert configuration.timing_variants[0][0] == 6
    assert configuration.completion_at is None


def test_family_compares_evaluated_formulas_in_newest_terms() -> None:
    source = replace(family(), timing_convention=TimingConvention.OLDEST)
    (configuration,) = tuple(source.configurations_at((6, 3, 1)))

    assert configuration.timing_variants == ((8, 2, 2, 2, 0, 0),)


def test_family_does_not_borrow_sample_measurements_or_completion() -> None:
    source = family(branch(volume="1000", opening_time="100"))
    assert lookup(fixed(), source).resolution.holder_ids == (1,)
    assert lookup(fixed(), source, title=RecordCriterion.FASTEST).resolution.holder_ids == (1,)
    result = lookup(source, title=RecordCriterion.FIRST)
    assert not result.resolution
    assert any(d.code == "unverified_completion" for d in result.configurations[0].diagnostics)


def test_undated_tie_loses_to_dated_build_and_is_reported() -> None:
    result = lookup(fixed(volume=60), family())
    assert result.resolution
    assert result.resolution.holder_ids == (1,)
    assert [(gap.build_id, gap.field) for gap in result.resolution.gaps] == [(2, "completion_at")]


@pytest.mark.parametrize("title", [RecordCriterion.FASTEST_SMALLEST, RecordCriterion.SMALLEST_FASTEST])
def test_alternatives_do_not_mix_volume_and_speed(title: RecordCriterion) -> None:
    source = family(branch("10", "10"), branch("100", "1"))
    competitor = (
        fixed(volume=10, opening_time=5)
        if title is RecordCriterion.FASTEST_SMALLEST
        else fixed(volume=20, opening_time=1)
    )
    result = lookup(competitor, source, title=title)
    assert result.resolution.holder_ids == (1,)
    assert len(result.configurations) == 3


def test_same_build_alternatives_do_not_require_completion_to_identify_holder() -> None:
    result = lookup(family(branch("10", "10"), branch("10", "1")))
    assert result.resolution.holder_ids == (2,)
    assert result.resolution.gaps == ()
    assert result.holder_configuration_ids == (0, 1)


def test_changing_winning_configurations_keeps_the_builds_holder_period_open() -> None:
    def dated(volume: str, year: int) -> ExpansionBranch:
        completion = ExpansionCompletion(
            opening=(6, 3, 1),
            completed_at=NOW.replace(year=year),
            evidence=ExpansionEvidence(source_message_id=42, text="6x3 completed"),
        )
        return branch(volume).model_copy(update={"completions": (completion,)})

    result = lookup(family(dated("30", 2024), dated("10", 2025), dated("10", 2025)))
    assert result.holder_configuration_ids == (1, 2)
    assert result.resolution.holder_ids == (2,)
    (period,) = DoorHolderHistory.reconstruct(result).periods
    assert (period.build_ids, period.configuration_ids) == ((2,), (0,))
    assert period.held_from == NOW.replace(year=2024)
    assert period.held_until is None


@pytest.mark.parametrize("title", list(RecordCriterion))
def test_unknown_membership_does_not_block_official_holder(title: RecordCriterion) -> None:
    source = family(parameter=ExpansionParameter(name="n", minimum=1, initial_steps=(), repeating_steps=(1,)))
    result = lookup(fixed(), source, title=title)
    assert result.resolution
    assert result.resolution.holder_ids == (1,)
    assert result.resolution.gaps == ()
    configuration = result.configurations[1]
    assert configuration.membership is PointStatus.UNRESOLVED
    assert configuration.diagnostics


def test_unknown_membership_alone_cannot_claim_record() -> None:
    source = family(parameter=ExpansionParameter(name="n", minimum=1, initial_steps=(), repeating_steps=(1,)))
    result = lookup(source)
    assert not result.resolution
    assert result.resolution.holder_ids == ()
    assert result.configurations[0].membership is PointStatus.UNRESOLVED


def test_document_without_branches_is_reported_but_does_not_block() -> None:
    # Ingestion keeps partial documents. One that names no opening size must not
    # unresolve every record in its category.
    source = replace(family(), parameterization=DoorParameterization(raw_description="unclear"))
    result = lookup(fixed(), source)
    assert result.resolution
    assert result.resolution.holder_ids == (1,)
    assert result.configurations[1].membership is PointStatus.UNMAPPED
    assert result.configurations[1].diagnostics[0].code == "missing"


def test_periodic_exclusions_do_not_block_fixed_door() -> None:
    source = family(
        parameter=ExpansionParameter(
            name="n",
            minimum=1,
            maximum_kind="unbounded",
            initial_steps=(),
            repeating_steps=(2,),
        )
    )
    result = lookup(fixed(), source)
    assert result.resolution.holder_ids == (1,)
    assert result.configurations[1].membership is PointStatus.OUTSIDE_DOMAIN
    assert lookup(source, width=7).resolution.holder_ids == (2,)


def test_floor_ceiling_and_large_openings_evaluate_directly() -> None:
    result = lookup(family(branch("10ceil(n/2)", "floor(n/2)")), width=9999)
    assert result.resolution.holder_ids == (2,)
    assert result.configurations[0].volume == 50000
    assert result.configurations[0].timing_variants[0][0] == 4999


def test_unknown_primary_metric_preserves_existing_exclusion_rule() -> None:
    result = lookup(fixed(), family(branch(volume="unsupported(n)")))
    assert result.resolution.holder_ids == (1,)
    assert result.configurations[1].volume is None
    assert result.configurations[1].diagnostics


def test_each_branch_reduces_its_own_slowest_timing_variant() -> None:
    source_branch = branch()
    source_branch = source_branch.model_copy(
        update={
            "timings": (
                ExpansionTiming(method="opening", expression="1", unit="game_tick", variant="best"),
                ExpansionTiming(method="opening", expression="20", unit="game_tick", variant="worst"),
            ),
        }
    )
    assert lookup(fixed(), family(source_branch), title=RecordCriterion.FASTEST).resolution.holder_ids == (1,)


@pytest.mark.parametrize("opening", [(0, 3, 1), (-1, 3, 1), (True, 3, 1), (1.5, 3, 1), (2**31, 3, 1), (3, 1)])
def test_request_rejects_invalid_opening(opening: tuple[object, ...]) -> None:
    with pytest.raises(ValidationError):
        DoorRecordLookup.model_validate({"opening": opening})


@pytest.mark.parametrize("values", [((7, "exact", "3"),), ((1, "exact", "3"), (1, "exact", "4"))])
def test_request_rejects_orphan_or_duplicate_thresholds(values: tuple[tuple[int, str, str], ...]) -> None:
    with pytest.raises(ValidationError):
        DoorRecordLookup.model_validate({"opening": (6, 3, 1), "restriction_ids": [1], "restriction_values": values})


def test_point_evidence_versions_preserve_old_publications() -> None:
    evidence = DoorRecordEvidence(evaluation=lookup(fixed()), sources=())
    assert evidence.calculator_version == "door-point-4"
    previous = evidence.model_dump(mode="json")
    previous["calculator_version"] = "door-point-1"
    assert DoorRecordEvidence.model_validate(previous).calculator_version == "door-point-1"


def test_a_dated_construction_only_competes_as_first_at_its_documented_opening() -> None:
    source = family(
        branch().model_copy(
            update={
                "completions": (
                    ExpansionCompletion(
                        opening=(6, 3, 1),
                        completed_at=NOW,
                        evidence=ExpansionEvidence(source_message_id=42, text="Finished the 6x3 on January 1."),
                    ),
                )
            }
        )
    )
    assert lookup(source, title=RecordCriterion.FIRST).resolution.holder_ids == (2,)
    assert not lookup(source, title=RecordCriterion.FIRST, width=7).resolution
    ranged = analyze_door_widths((fixed(volume=60), source), height=3, minimum=6, maximum=6)
    assert ranged.analysis.regions[0].resolution.holder_ids == (1, 2)


def test_frontier_credit_follows_each_familys_supported_openings() -> None:
    def ranged(build_id: int, start: int, end: int) -> CandidateBuild:
        parameter = ExpansionParameter(
            name="n", minimum=start, maximum=end, maximum_kind="finite", initial_steps=(), repeating_steps=(1,)
        )
        source = family(branch("10n", "4"), parameter=parameter)
        return replace(source, candidate=replace(source.candidate, build_id=build_id))

    families = (ranged(1, 3, 8), ranged(2, 6, 12))
    for width, holders in ((3, (1,)), (5, (1,)), (6, (1, 2)), (8, (1, 2)), (9, (2,)), (12, (2,))):
        result = lookup(*families, title=RecordCriterion.FRONTIER, width=width)
        assert result.frontier_configurations is not None
        (point,) = result.frontier_configurations.points
        assert point.volume == 10 * width
        assert result.resolution.holder_ids == holders
        assert tuple(result.configurations[i].build_id for i in point.holder_ids) == holders


def test_family_can_hold_two_points_and_tie_a_third_at_one_opening() -> None:
    completion = ExpansionCompletion(
        opening=(6, 3, 1),
        completed_at=NOW,
        evidence=ExpansionEvidence(source_message_id=42, text="6x3 completed"),
    )
    source = family(
        branch("20", "12"),
        branch("40", "9"),
        branch("60", "6").model_copy(update={"completions": (completion,)}),
    )
    earlier = fixed(volume=60, opening_time=6)
    earlier = replace(earlier, candidate=replace(earlier.candidate, completion_at=NOW.replace(year=2025)))
    result = lookup(earlier, source, title=RecordCriterion.FRONTIER)
    assert result.frontier_configurations is not None
    points = (
        BuildCredit(c.as_candidate() for c in result.configurations).frontier(result.frontier_configurations).points
    )
    assert [(p.volume, p.holder_ids, p.tied_ids) for p in points] == [
        (20, (2,), ()),
        (40, (2,), ()),
        (60, (1,), (2,)),
    ]
    assert result.resolution.holder_ids == (1, 2)
    assert result.resolution.tied_ids == ()
