from datetime import UTC, datetime

import pytest
from whenever import Instant

from squid.core.builds.domain.models import BuildKind
from squid.core.builds.domain.timing import TimingConvention
from squid.core.builds.models import Door, Entrance, Extender, Utility
from squid.core.records.application.computation.brackets import EditionBuilds
from squid.core.records.application.computation.calculator import RecordCalculator
from squid.core.records.application.computation.snapshots import RecordSnapshot
from squid.core.records.domain import RecordCriterion, TimingVariant
from squid.core.records.infrastructure.candidates import door_candidate, extender_candidate, pattern_candidate
from squid.core.tags.models import (
    TagAssignment,
    TagAuthority,
    TagDefinition,
    TagModerationStatus,
    TagSemanticKind,
    TagValueType,
)


def test_an_extender_competes_on_its_own_timings() -> None:
    extender = Extender(id=1, orientation="Upward", extension_length=3, extension_time=4, retraction_time=6)

    candidate = extender_candidate(extender, versions=frozenset())

    assert candidate is not None
    assert candidate.candidate.timing_variants == (TimingVariant((6, 4, None, None)),)


@pytest.mark.parametrize(
    ("convention", "offset"),
    [(TimingConvention.OLDEST, 2), (TimingConvention.MID, -1), (TimingConvention.NEWEST, 0), (None, 0)],
)
def test_door_records_compare_in_newest_terms(convention: TimingConvention | None, offset: int) -> None:
    door = Door(
        id=1,
        orientation="Door",
        door_width=2,
        door_height=2,
        timing_convention=convention,
        normal_opening_time=12,
        visible_closing_time=20,
        closing_reset_time=-1,
    )
    source = door_candidate(door, versions=frozenset())
    assert source is not None
    assert source.candidate.timing_variants == (TimingVariant((12 + offset, None, None, 20 + offset, None, -1)),)
    assert (door.normal_opening_time, door.visible_closing_time) == (12, 20)


def test_pattern_records_separate_utility_types_and_entrance_openings() -> None:
    def typed(build: Utility | Entrance, pattern: int):
        definition = TagDefinition(
            id=pattern,
            stable_key=f"pattern_{pattern}",
            display_name=f"Pattern {pattern}",
            authority=TagAuthority.OFFICIAL,
            semantic_kind=TagSemanticKind.PATTERN,
            value_type=TagValueType.NONE,
            moderation_status=TagModerationStatus.APPROVED,
        )
        assignment = TagAssignment(definition)
        assignment.tag_id = pattern
        build.tags.append(assignment)
        build.completion_at = Instant(datetime(2025, 1, build.id, tzinfo=UTC))
        build.width, build.height, build.depth = build.id, 4, 3
        if isinstance(build, Entrance):
            assert build.catalogue_name.inline == f"{build.door_width}x2 Pattern {pattern}"
        candidate = pattern_candidate(build, versions=frozenset())
        assert candidate is not None
        return candidate

    calculator = RecordCalculator()
    for kind, sources in (
        (BuildKind.UTILITY, (typed(Utility(id=1), 10), typed(Utility(id=2), 10), typed(Utility(id=3), 11))),
        (
            BuildKind.ENTRANCE,
            tuple(
                typed(Entrance(id=i, door_width=width, door_height=2, normal_opening_time=10 - i), 12)
                for i, width in enumerate((2, 2, 3), 1)
            ),
        ),
    ):
        snapshot = RecordSnapshot(
            rules_revision_id=1,
            kind=kind,
            version_ids=(None,),
            sources=sources,
            requested=(),
            captured_at=datetime.now(UTC),
            full=True,
        )
        pool = EditionBuilds(snapshot.sources, "Java").scope(None)
        categories = {
            k: calculator.planner.make_category(m, requested=False)
            for base in pool.sizes
            for k, m in pool.categories_at(base, max_size=8).items()
        }
        assert len(categories) == 2
        shared = next(row for row in categories.values() if len(row.candidates) == 2)
        assert shared.identity.kind == kind
        results = {r.criterion: r.ranking.holder_ids for r in calculator.resolve_category(snapshot, None, shared)}
        assert results[RecordCriterion.SMALLEST] == (1,)
        assert results[RecordCriterion.FIRST] == (1,)
        if kind == BuildKind.UTILITY:
            assert shared.category_text.catalogue_name.inline == "Pattern 10"
            assert set(results) == {RecordCriterion.SMALLEST, RecordCriterion.FIRST}
        else:
            assert shared.category_text.catalogue_name.inline == "2x2 Pattern 12"
            assert results[RecordCriterion.FASTEST] == (2,)
            assert results[RecordCriterion.FRONTIER] == (1, 2)
    assert pattern_candidate(Utility(id=4), versions=frozenset()) is None
