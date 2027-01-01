from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal
from unittest.mock import Mock

import anyio

from squid.core.builds.domain.models import BuildKind
from squid.core.records.application import RecordComputationService
from squid.core.records.application.candidates import CandidateBuild, CandidateTag
from squid.core.records.application.computation.snapshots import RecordSnapshot
from squid.core.records.application.doors.queries import DoorPointQuery, DoorPointResult
from squid.core.records.domain import Candidate, DoorCategory, ExtenderCategory, RecordCriterion
from squid.core.records.domain.categories import CategoryIdentity, DoorShape
from squid.core.records.domain.models import DOOR_TIMING_METHODS, RecordTagRole, TimingVariant
from squid.core.records.domain.ranking import resolve_record
from tests.support.database import TEST_WORKER
from tests.unit.records.application.test_live import family


def test_captured_inputs_preserve_tag_types_and_compute_deterministically() -> None:
    numeric = CandidateTag(
        1,
        RecordTagRole.RESTRICTION,
        "Height",
        value_type="numeric",
        assigned_value=Decimal("1.25"),
        category_value=Decimal("2"),
        record_operator="at_most",
    )
    text = CandidateTag(2, RecordTagRole.RESTRICTION, "Material", value_type="text", assigned_value="1.25")
    snapshot = RecordSnapshot(
        rules_revision_id=1,
        kind=BuildKind.DOOR,
        version_ids=(None,),
        captured_at=datetime(2026, 1, 1, tzinfo=UTC),
        requested=(),
        sources=(
            CandidateBuild(
                BuildKind.DOOR,
                Candidate(1, fixed_volume=10),
                frozenset({2, 1}),
                (numeric, text),
                (),
                door=DoorCategory((), (), "2x2", (), "Door"),
                door_opening=(2, 2, 1),
            ),
        ),
    )

    assert isinstance(snapshot.sources[0].restrictions[0].assigned_value, Decimal)
    assert isinstance(snapshot.sources[0].restrictions[1].assigned_value, str)
    service = RecordComputationService(
        uow_factory=Mock(), compute_limiter=anyio.CapacityLimiter(1), actor=TEST_WORKER.effective
    )
    assert service.compute_snapshot(snapshot) == service.compute_snapshot(snapshot)


def test_editions_keep_independent_all_time_and_current_holders() -> None:
    java = CandidateBuild(
        BuildKind.DOOR,
        Candidate(1, fixed_volume=20),
        frozenset({1}),
        (),
        (),
        door=DoorCategory((), (), "2x2", (), "Door"),
        door_opening=(2, 2, 1),
    )
    bedrock = replace(
        java, candidate=Candidate(2, fixed_volume=10), editions=frozenset({"Bedrock"}), version_ids=frozenset({2})
    )
    snapshot = RecordSnapshot(
        rules_revision_id=1,
        kind=BuildKind.DOOR,
        version_ids=(None, 1, 2),
        bedrock_pin=2,
        bedrock_version_ids=frozenset({2}),
        sources=(java, bedrock),
        requested=(),
        captured_at=datetime.now(UTC),
        full=True,
    )
    batch = RecordComputationService(
        uow_factory=Mock(), compute_limiter=anyio.CapacityLimiter(1), actor=TEST_WORKER.effective
    ).compute_snapshot(snapshot)
    java_key = CategoryIdentity(DoorShape("2x2", "Door"))
    assert {
        (r.version_id, r.category.identity): r.ranking.holder_ids
        for r in batch.records
        if r.criterion is RecordCriterion.SMALLEST
    } == {
        (None, java_key): (1,),
        (1, java_key): (1,),
        (None, replace(java_key, edition="Bedrock")): (2,),
        (2, replace(java_key, edition="Bedrock")): (2,),
    }


def test_dual_edition_record_uses_only_its_editions_predicates() -> None:
    tag = CandidateTag(3, RecordTagRole.RESTRICTION, "Java mechanic", edition="Java")
    pattern = CandidateTag(4, RecordTagRole.PATTERN, "Bedrock pattern", edition="Bedrock")
    build = CandidateBuild(
        BuildKind.DOOR,
        Candidate(1, fixed_volume=20),
        frozenset(),
        (tag,),
        (pattern,),
        door=DoorCategory((), (), "2x2", (pattern.title_tag(),), "Door"),
        editions=frozenset({"Java", "Bedrock"}),
    )
    java = build.for_edition("Java")
    bedrock = build.for_edition("Bedrock")
    assert java.restrictions == (tag,)
    assert java.types == ()
    assert java.door is not None
    assert java.door.types == ()
    assert bedrock.restrictions == ()
    assert bedrock.types == (pattern,)


def test_fixed_publication_preserves_the_existing_rank_for_every_door_criterion() -> None:
    # A missing secondary timing on both builds can decide a later comparison.
    # Both the winner and the other build keep their original gap entries.
    opening = (5, 7, 2)
    candidates = tuple(
        CandidateBuild(
            BuildKind.DOOR,
            Candidate(
                id,
                datetime(2026, 1, id, tzinfo=UTC),
                20,
                (TimingVariant((5, None, id, None, None, None)),),
            ),
            frozenset(),
            (),
            (),
            door=DoorCategory((), (), "5x7x2", (), "Door"),
            door_opening=opening,
        )
        for id in (1, 2)
    )
    snapshot = RecordSnapshot(
        rules_revision_id=1,
        kind=BuildKind.DOOR,
        version_ids=(None,),
        sources=candidates,
        requested=(),
        captured_at=datetime.now(UTC),
        full=True,
    )
    batch = RecordComputationService(
        uow_factory=Mock(), compute_limiter=anyio.CapacityLimiter(1), actor=TEST_WORKER.effective
    ).compute_snapshot(snapshot)
    assert {r.criterion for r in batch.records} == set(RecordCriterion)
    for record in batch.records:
        expected = resolve_record(record.criterion, [s.candidate for s in candidates], DOOR_TIMING_METHODS)
        assert record.ranking == expected
        point = DoorPointQuery(opening=opening, criterion=record.criterion)
        assert DoorPointResult.evaluate(point, None, candidates, snapshot.captured_at).evaluation.ranking == expected


def test_discovery_and_lookup_preserve_stored_text_limits() -> None:
    source = family()
    text = "long restriction value " * 8
    tag = CandidateTag(
        5, RecordTagRole.RESTRICTION, "Material", value_type="text", assigned_value=text, record_operator="exact"
    )
    source = replace(source, door=DoorCategory((), (), "variable", (), "Door"), restrictions=(tag,))
    snapshot = RecordSnapshot(
        rules_revision_id=1,
        kind=BuildKind.DOOR,
        version_ids=(None,),
        requested=(),
        captured_at=datetime.now(UTC),
        full=True,
        sources=(source,),
    )
    batch = RecordComputationService(
        uow_factory=Mock(), compute_limiter=anyio.CapacityLimiter(1), actor=TEST_WORKER.effective
    ).compute_snapshot(snapshot)
    assert batch.multi_size_records is not None
    restricted = next(row for row in batch.multi_size_records if row.query.restriction_ids)
    assert restricted.query.restriction_values == ((5, "exact", text),)
    query = DoorPointQuery.model_validate({**restricted.query.model_dump(), "opening": (6, 3, 1)})
    assert query.key == restricted.query.key
    assert query.model_copy(update={"opening": (7, 3, 1)}).key == query.key
    assert DoorPointResult.evaluate(query, None, (source,), snapshot.captured_at).evaluation.ranking.holder_ids == (2,)


def test_extender_frontier_compares_retraction_at_a_known_length() -> None:
    sources = tuple(
        CandidateBuild(
            BuildKind.EXTENDER,
            Candidate(i, fixed_volume=volume, timing_variants=(TimingVariant((ticks, 4, 2, 1)),)),
            frozenset(),
            (),
            (),
            extender=ExtenderCategory((), "Horizontal", length, ()),
        )
        for i, length, volume, ticks in ((1, 3, 10, 5), (2, 3, 14, 3), (3, None, 1, 1))
    )
    batch = RecordComputationService(
        uow_factory=Mock(), compute_limiter=anyio.CapacityLimiter(1), actor=TEST_WORKER.effective
    ).compute_snapshot(
        RecordSnapshot(
            rules_revision_id=1,
            kind=BuildKind.EXTENDER,
            version_ids=(None,),
            sources=sources,
            captured_at=datetime.now(UTC),
            requested=(),
            full=True,
        )
    )
    (record,) = (r for r in batch.records if r.criterion is RecordCriterion.FRONTIER)
    assert record.frontier is not None
    assert [(p.volume, p.timings, p.holder_ids) for p in record.frontier.points] == [
        (10, (5, 4, 2, 1), (1,)),
        (14, (3, 4, 2, 1), (2,)),
    ]
