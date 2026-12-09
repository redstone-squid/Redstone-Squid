from dataclasses import replace
from decimal import Decimal

import pytest

from squid.core.records.application.candidates import CandidateTag
from squid.core.records.application.computation.calculator import RecordCalculator
from squid.core.records.application.computation.rules_review import RulesReview, SmallestHolder
from squid.core.records.application.computation.snapshots import RecordSnapshot
from squid.core.records.domain import BuildKind, DoorCategory
from squid.core.records.domain import resolution as ranking
from squid.core.records.domain.models import RecordTagRole
from tests.unit.records.application.test_live import NOW, family, fixed


def test_replay_preserves_inputs_and_reports_the_effect_of_a_rule_change(monkeypatch: pytest.MonkeyPatch) -> None:
    numeric = CandidateTag(
        10,
        RecordTagRole.RESTRICTION,
        "Height",
        value_type="numeric",
        assigned_value=Decimal("1.234567890123456789"),
        record_operator="at_most",
    )
    text = CandidateTag(20, RecordTagRole.RESTRICTION, "Material", value_type="text", assigned_value="001.250")
    door = DoorCategory((), (), "6x3", (), "Door")
    sources = (
        replace(fixed(), door=door, version_ids=frozenset({1, 2}), restrictions=(numeric, text)),
        replace(family(), door=door, version_ids=frozenset({2})),
    )
    snapshot = RecordSnapshot(
        kind=BuildKind.DOOR,
        rules_revision_id=1,
        sources=sources,
        version_ids=(None, 1, 2),
        release_names={1: "A", 2: "B"},
        captured_at=NOW,
        requested=(),
        full=True,
    )
    calculator = RecordCalculator()
    review = RulesReview.model_validate_json(RulesReview.capture(snapshot, calculator).model_dump_json())
    assert review.snapshot == snapshot
    assert review.changes(calculator) == ()

    # Try a rule that awards the title to the earliest completed entrant.
    monkeypatch.setattr(ranking, "resolve_smallest", ranking.resolve_first)
    changes = review.changes(calculator)
    assert [(row.category.shape, row.version_id) for row in changes] == [
        (review.baseline[0].category.shape, None),
        (review.baseline[0].category.shape, 2),
    ]
    for row in changes:
        assert row.before is not None
        assert row.before.holders == (SmallestHolder(2, 60),)
        assert row.after is not None
        assert row.after.holders == (SmallestHolder(1, 100),)
