"""A record preview keeps only the results a submitter or reviewer would act on."""

from squid.core.catalogue.domain.titles import CatalogueName, FormalHeading
from squid.core.records.application.frontier_impact import FrontierImpact
from squid.core.records.application.preview import PreviewOutcome, PreviewRecord, PreviewRow, RecordImpact
from squid.core.records.domain import RecordCriterion, RecordFact
from squid.core.records.domain.categories import CategoryIdentity, DoorShape
from squid.core.records.domain.frontier import Frontier, FrontierPoint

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


def test_a_frontier_compares_only_the_points_around_the_build() -> None:
    unknown = FrontierPoint(42, (None, None), (1,), ())
    beaten = FrontierPoint(55, (60, 60), (2,), ())
    faster = FrontierPoint(56, (42, 30), (3,), ())
    fastest = FrontierPoint(243, (3, 0), (4,), ())
    mine = FrontierPoint(54, (42, 42), (9,), ())
    before = Frontier((unknown, beaten, faster, fastest))
    after = Frontier((unknown, mine, faster, fastest))
    timings = (RecordFact.OPENING, RecordFact.CLOSING)

    impact = FrontierImpact.compare(9, before, after, timings, mine)
    assert impact.is_new
    assert [(rival.role, rival.point, rival.unmeasured) for rival in impact.rivals] == [
        ("displaced", beaten, None),
        ("smaller", unknown, RecordFact.OPENING),
        ("faster", faster, None),
    ]
    # Closing time stays, because it alone separates the build from the next point.
    assert impact.with_deciding_timings().timings == timings

    slow = FrontierPoint(60, (50, 50), (), ())
    lost = FrontierImpact.compare(9, before, before, timings, slow)
    assert (lost.points, [(rival.role, rival.point) for rival in lost.rivals]) == ((slow,), [("beaten_by", faster)])
    assert lost.with_deciding_timings().timings == (RecordFact.OPENING,)
