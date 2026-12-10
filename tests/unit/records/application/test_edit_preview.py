"""An edit's record preview says how each record's standing would change."""

from datetime import UTC, datetime

from squid.core.catalogue.domain.titles import CatalogueName, FormalHeading
from squid.core.records.application.preview import PreviewOutcome, PreviewRecord, RecordPreview
from squid.core.records.domain import RecordCriterion
from squid.core.records.domain.models import RecordRelease


def record(name: str, outcome: PreviewOutcome, release: int | None = None) -> PreviewRecord:
    return PreviewRecord(
        None,
        "Java",
        CatalogueName(FormalHeading(name, None), name),
        RecordCriterion.FASTEST,
        RecordRelease(release, 1, 21, release) if release is not None else None,
        outcome,
        (),
        (),
    )


def preview(*records: PreviewRecord) -> RecordPreview:
    return RecordPreview(3, datetime.now(UTC), (), records)


def test_an_edit_preview_pairs_each_record_with_its_standing_before_the_edit() -> None:
    current = preview(
        record("Fastest door", "loses"), record("Fastest door", "holds", 7), record("Smallest door", "holds")
    )
    proposed = preview(
        record("Fastest door", "holds"), record("Fastest door", "holds", 7), record("Fastest wall", "loses")
    )

    compared = proposed.compared_with(current)

    assert compared.compared
    assert [(r.catalogue_name.inline, r.previous_outcome, r.outcome) for r in compared.records] == [
        ("Fastest door", "loses", "holds"),
        ("Fastest door", "holds", "holds"),
        ("Fastest wall", None, "loses"),
    ]
    assert [(r.catalogue_name.inline, r.outcome) for r in compared.left] == [("Smallest door", "holds")]
