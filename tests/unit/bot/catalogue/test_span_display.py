"""Discord writes a record's ranges of sizes the way the website does."""

import pytest

from squid.bot.catalogue.span_display import span_lines
from squid.core.builds.domain.openings import OpeningGrid, OpeningStep
from squid.core.records.application.read_models import VolumeRange
from squid.core.records.domain.regions.openings import DoorWinningRegion
from squid.core.records.domain.regions.spans import OpeningSpan, SpanShape
from squid.core.records.domain.resolution import RecordResolution
from squid.core.search.application.results import SpanRange, SpanSearchHit
from tests.support.catalogue import catalogue_name

HIGH = OpeningSpan(shape=SpanShape.HEIGHT, size=3)
ANY = OpeningSpan(shape=SpanShape.ANY)


@pytest.mark.parametrize(
    ("span", "steps", "sizes"),
    [
        (HIGH, (), "5 wide"),
        (HIGH, (OpeningStep(delta=(1, 0, 0), last=None),), "5 wide and up"),
        (HIGH, (OpeningStep(delta=(1, 0, 0), last=3),), "5 to 8 wide"),
        (HIGH, (OpeningStep(delta=(2, 0, 0), last=None),), "5, 7, 9, \N{HORIZONTAL ELLIPSIS} wide"),
        (ANY, (OpeningStep(delta=(1, 0, 0), last=None),), "5 wide and up \N{MIDDLE DOT} 3 high"),
        (ANY, (OpeningStep(delta=(1, 1, 0), last=None),), "Some sizes"),
    ],
)
def test_ranges_are_written_in_the_sizes_the_record_leaves_open(
    span: OpeningSpan, steps: tuple[OpeningStep, ...], sizes: str
) -> None:
    region = DoorWinningRegion(
        domain=OpeningGrid(origin=(5, 3, 1), steps=steps),
        resolution=RecordResolution(holder_ids=(1,)),
        configurations=(),
    )
    hit = SpanSearchHit(
        "1", catalogue_name("Smallest", None), span, ranges=(SpanRange(region, volume=VolumeRange(20, None)),)
    )
    (line,) = span_lines(hit)
    assert line.resolve() == f"{sizes}: No public record-holding build, 20 blocks and up"
