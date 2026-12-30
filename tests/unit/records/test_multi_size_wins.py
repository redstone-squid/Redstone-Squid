"""A door's page lists the broadest ranges it wins and leaves out what they imply."""

from datetime import UTC, datetime

import pytest

from squid.core.builds.domain.openings import OpeningGrid, OpeningStep
from squid.core.catalogue.domain.titles import FormattedTitle
from squid.core.records.application.doors.live import DoorRecordQuery
from squid.core.records.application.doors.multi_size_records import MultiSizeWins, StoredMultiSizeRecord
from squid.core.records.domain.categories import CategoryIdentity, DoorShape
from squid.core.records.domain.models import Ranking
from squid.core.records.domain.regions.openings import DoorRegionResult, DoorWinningRegion
from squid.core.records.domain.regions.spans import OpeningSpan, SpanShape
from squid.core.records.domain.regions.widths import RegionAnalysisStatus

HIGH = OpeningSpan(shape=SpanShape.HEIGHT, size=3)
ANY = OpeningSpan(shape=SpanShape.ANY)
WIDER = OpeningStep(delta=(1, 0, 0), last=None)
TALLER = OpeningStep(delta=(0, 1, 0), last=None)


def _record(
    id_: int, span: OpeningSpan, *grids: OpeningGrid, restrictions: tuple[int, ...] = ()
) -> StoredMultiSizeRecord:
    regions = tuple(
        DoorWinningRegion(domain=grid, ranking=Ranking(holder_ids=(1,)), configurations=((1, 0),)) for grid in grids
    )
    return StoredMultiSizeRecord(
        id=id_,
        query=DoorRecordQuery(orientation="Door", restriction_ids=frozenset(restrictions)),
        span=span,
        title=FormattedTitle.from_parts([]),
        result=DoorRegionResult(status=RegionAnalysisStatus.EXACT, regions=regions),
        formulas=(),
        release=None,
        changed_at=datetime(2026, 1, 1, tzinfo=UTC),
        retired=False,
    )


def _grid(width: int, *steps: OpeningStep, height: int = 3) -> OpeningGrid:
    return OpeningGrid(origin=(width, height, 1), steps=steps)


@pytest.mark.parametrize(
    ("records", "shown"),
    [
        # A restricted record says nothing new with the same sizes, and something with more.
        ((_record(1, HIGH, _grid(7, WIDER)), _record(2, HIGH, _grid(7, WIDER), restrictions=(9,))), [1]),
        ((_record(1, HIGH, _grid(7, WIDER)), _record(2, HIGH, _grid(5, WIDER), restrictions=(9,))), [1, 2]),
        # Winning at any size includes every 3 high door.
        ((_record(1, HIGH, _grid(7, WIDER)), _record(2, ANY, _grid(1, WIDER, TALLER, height=1))), [2]),
        ((_record(1, HIGH, _grid(7, WIDER)), _record(2, ANY, _grid(1, TALLER, height=1))), [1, 2]),
    ],
)
def test_implied_ranges_are_left_out(records: tuple[StoredMultiSizeRecord, ...], shown: list[int]) -> None:
    won = MultiSizeWins.from_records(1, records)
    assert [span.record.id for span in won.headlines().wins] == shown


@pytest.mark.parametrize(
    ("size", "restrictions", "all_time", "covered"),
    [
        ("8x3", (), True, True),
        ("8x3", (9,), True, True),
        ("6x3", (), True, False),
        ("8x4", (), True, False),
        # An all-time range doesn't explain a record held only in one release.
        ("8x3", (), False, False),
    ],
)
def test_ranges_cover_records_at_the_sizes_they_include(
    size: str, restrictions: tuple[int, ...], all_time: bool, covered: bool
) -> None:
    won = MultiSizeWins.from_records(1, (_record(1, HIGH, _grid(7, WIDER)),))
    category = CategoryIdentity(DoorShape(size, "Door"), restrictions)
    assert won.covers(category, all_time=all_time, releases=() if all_time else (4,)) is covered
