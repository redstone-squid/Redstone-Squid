"""A record preview keeps only the results a submitter or reviewer would act on."""

from squid.core.catalogue.domain.titles import CatalogueName, FormalHeading
from squid.core.records.application.preview import PreviewOutcome, PreviewRecord, PreviewRow, RecordImpact
from squid.core.records.domain import RecordCriterion, RecordFact
from squid.core.records.domain.categories import CategoryIdentity, DoorShape

FASTEST, SMALLEST = RecordCriterion.FASTEST, RecordCriterion.SMALLEST


def row(
    criterion: RecordCriterion, outcome: PreviewOutcome, *restrictions: int, missing: tuple[RecordFact, ...] = ()
) -> PreviewRow:
    name = f"{criterion} {restrictions}"
    return (CategoryIdentity(DoorShape("2x2", "Door"), restrictions), criterion), PreviewRecord(
        None, "Java", CatalogueName(FormalHeading(name, None), name), criterion, None, outcome, missing, ()
    )


def summary(rows: tuple[PreviewRow, ...]) -> list[tuple[RecordCriterion, tuple[int, ...], str | None, str]]:
    return [(key[1], key[0].restriction_ids, record.previous_outcome, record.outcome) for key, record in rows]


def test_a_submission_lists_only_the_broadest_titles_it_takes() -> None:
    impact = RecordImpact.of_submission(
        (
            row(SMALLEST, "loses"),
            row(SMALLEST, "holds", 1),
            row(SMALLEST, "holds", 1, 2),
            row(SMALLEST, "holds", 3),
            row(RecordCriterion.FASTEST_SMALLEST, "holds", 1),
            row(RecordCriterion.FRONTIER, "holds", 1, 2),
            row(FASTEST, "undecided", missing=(RecordFact.COMPLETION_AT, RecordFact.OPENING)),
            row(FASTEST, "undecided", 1, missing=(RecordFact.OPENING,)),
        )
    )

    assert summary(impact.records) == [(SMALLEST, (1,), None, "holds"), (SMALLEST, (3,), None, "holds")]
    assert impact.missing == ("opening_time",)


def test_an_edit_lists_only_changed_titles() -> None:
    impact = RecordImpact.of_edit(
        proposed=(
            row(SMALLEST, "holds"),
            row(SMALLEST, "holds", 2),  # Newly entered, but it follows from the unchanged title above.
            row(FASTEST, "loses"),
            row(FASTEST, "loses", 2),
            row(RecordCriterion.SMALLEST_FASTEST, "undecided", missing=(RecordFact.OPENING,)),
        ),
        current=(
            row(SMALLEST, "holds"),
            row(SMALLEST, "holds", 1),
            row(FASTEST, "holds"),
            row(RecordCriterion.SMALLEST_FASTEST, "undecided", missing=(RecordFact.OPENING,)),
        ),
    )

    assert summary(impact.records) == [(FASTEST, (), "holds", "loses")]
    assert summary(impact.left) == [(SMALLEST, (1,), None, "holds")]
    assert impact.missing == ()
