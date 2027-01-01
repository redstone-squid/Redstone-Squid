"""Public measurements and holder summaries for published records."""

from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Self

from squid.core.builds.application.durations import TICKS_PER_SECOND, TimeUnit
from squid.core.builds.application.queries import PublicBuildCreator, PublicBuildPreview, PublicBuildSummary
from squid.core.builds.domain.models import PublicBuildStatus
from squid.core.catalogue.domain.titles import CatalogueName
from squid.core.records.domain.models import TimingMethod, timing_methods
from squid_i18n import DATETIME, NUMBER, tr

_TIMING_NAMES = {
    TimingMethod.OPENING_VISIBLE: "visible_opening_time",
    TimingMethod.CLOSING_VISIBLE: "visible_closing_time",
}


class MetricUnit(StrEnum):
    BLOCKS = "blocks"
    BLOCKS_PER_TILE = "blocks_per_tile"
    GAME_TICKS = "game_ticks"
    BLOCKS_PER_SECOND = "blocks_per_second"
    DATE = "date"
    """An ISO 8601 date and time."""


@dataclass(frozen=True, slots=True)
class RecordMetric:
    """A holder measurement; `display` is rendered in the locale current at construction."""

    value: int | float | str
    unit: MetricUnit
    display: str

    @classmethod
    def render(cls, value: int | float | str, unit: MetricUnit) -> Self:
        if isinstance(value, str):
            moment = datetime.fromisoformat(value)
            display = tr(t"records-metric-date = {DATETIME(moment, date_style='medium', time_zone='UTC')}")
        elif unit is MetricUnit.BLOCKS:
            display = tr(t"records-metric-blocks = {NUMBER(value)} blocks")
        elif unit is MetricUnit.BLOCKS_PER_TILE:
            display = tr(t"records-metric-blocks-per-tile = {NUMBER(value)} blocks per tile")
        elif unit is MetricUnit.BLOCKS_PER_SECOND:
            display = tr(t"records-metric-speed = {NUMBER(value, maximum_fraction_digits=2)} b/s")
        else:
            display = TimeUnit.for_timings([int(value)]).text(int(value))
        return cls(value, unit, display.resolve())

    @classmethod
    def from_pace(cls, pace: float) -> Self:
        """The speed of a flying machine that takes `pace` game ticks per block."""
        return cls.render(TICKS_PER_SECOND / pace, MetricUnit.BLOCKS_PER_SECOND)


def snapshot_values(kind: str, snapshot: Mapping[str, object]) -> Iterator[tuple[str, int | float | str, MetricUnit]]:
    """Yield the known measurements in a stored holder snapshot.

    Timings are stored as a vector in the kind's timing-method order; unknown
    entries are skipped, as are measurements the holder's configurations disagree on.
    """
    if type(volume := snapshot.get("volume")) is int:
        yield "volume", volume, MetricUnit.BLOCKS_PER_TILE if snapshot.get("per_tile") else MetricUnit.BLOCKS
    if isinstance(speed := snapshot.get("speed"), int | float):
        yield "speed", speed, MetricUnit.BLOCKS_PER_SECOND
    if isinstance(timing := snapshot.get("timing"), list):
        for method, value in zip(timing_methods(kind), timing, strict=False):
            if type(value) is int:
                yield _TIMING_NAMES.get(method, f"{method}_time"), value, MetricUnit.GAME_TICKS
    if isinstance(completion := snapshot.get("completion_at"), str):
        yield "completion_at", completion, MetricUnit.DATE


def holder_metrics(kind: str, snapshot: Mapping[str, object]) -> dict[str, RecordMetric]:
    """Render a stored holder snapshot as public metrics."""
    return {name: RecordMetric.render(value, unit) for name, value, unit in snapshot_values(kind, snapshot)}


@dataclass(frozen=True, slots=True)
class PatternExample:
    """A public holder whose preview illustrates a pattern."""

    build_id: int
    name: str
    preview: PublicBuildPreview


@dataclass(frozen=True, slots=True)
class RecordHolderSummary:
    """The public card facts for a build that holds or held a record."""

    build_id: int
    catalogue_name: CatalogueName
    creators: tuple[PublicBuildCreator, ...]
    preview: PublicBuildPreview | None

    given_name: str | None = None
    status: PublicBuildStatus = PublicBuildStatus.UNKNOWN
    details_need_verification: bool = False

    @classmethod
    def from_build(cls, build: PublicBuildSummary) -> Self:
        return cls(
            build.id,
            build.catalogue_name,
            build.creators,
            build.preview,
            build.given_name,
            build.status,
            build.details_need_verification,
        )
