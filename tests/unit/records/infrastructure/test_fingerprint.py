from dataclasses import replace
from datetime import UTC, datetime, timedelta

from squid.core.records.application.doors.live import DoorRecordLookup, evaluate_door_record
from squid.core.records.application.models import CandidateBuild, CategoryCandidates, ComputedRecordResult
from squid.core.records.domain import (
    BuildKind,
    Candidate,
    RecordCriterion,
    RecordResolution,
    VersionScope,
)
from squid.core.records.domain.categories import CategoryIdentity, DoorShape
from squid.core.records.domain.door_evidence import DoorRecordEvidence
from squid.core.records.infrastructure.fingerprint import record_fingerprint
from tests.support.catalogue import formatted_title


def record() -> ComputedRecordResult:
    category = CategoryCandidates(
        CategoryIdentity(DoorShape("2x2", "Door"), ()),
        (),
        formatted_title("2x2 Door"),
        (Candidate(1, fixed_volume=10), Candidate(2, fixed_volume=20)),
        dimensions=(2, 2),
    )
    return ComputedRecordResult(
        RecordCriterion.SMALLEST,
        VersionScope.ALL_TIME,
        None,
        category,
        formatted_title("Smallest 2x2 Door"),
        RecordResolution(holder_ids=(1,)),
    )


def test_losing_candidate_changes_do_not_republish() -> None:
    original = record()
    changed = replace(original.category, candidates=(Candidate(2, fixed_volume=30), Candidate(1, fixed_volume=10)))
    assert record_fingerprint(original) == record_fingerprint(replace(original, category=changed))


def test_holder_metrics_and_wording_change_fingerprint() -> None:
    original = record()
    changed = replace(original.category, candidates=(Candidate(1, fixed_volume=9), Candidate(2, fixed_volume=20)))
    assert record_fingerprint(original) != record_fingerprint(replace(original, category=changed))
    assert record_fingerprint(original) != record_fingerprint(
        replace(original, title=formatted_title("Smallest 2x2 Doors"))
    )


def test_evaluation_timestamp_does_not_hide_substantive_evidence_changes() -> None:
    original = record()
    evaluated = evaluate_door_record(
        DoorRecordLookup(opening=(2, 2, 1)),
        (CandidateBuild(BuildKind.DOOR, Candidate(1, fixed_volume=10), frozenset(), (), (), door_opening=(2, 2, 1)),),
        evaluated_at=datetime(2026, 1, 1, tzinfo=UTC),
    )
    evidence = DoorRecordEvidence(evaluation=evaluated, sources=())
    first = replace(original, door_evidence=evidence)
    later = evidence.model_copy(
        update={"evaluation": replace(evaluated, evaluated_at=evaluated.evaluated_at + timedelta(days=1))}
    )
    assert record_fingerprint(first) == record_fingerprint(replace(original, door_evidence=later))
    changed = evidence.model_copy(
        update={"evaluation": replace(evaluated, configurations=(replace(evaluated.configurations[0], volume=9),))}
    )
    assert record_fingerprint(first) != record_fingerprint(replace(original, door_evidence=changed))
