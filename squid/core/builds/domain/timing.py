"""Build timing fields and the conventions used for entrance movement."""

from enum import StrEnum

_OPENING = "normal_opening_time"
_CLOSING = "normal_closing_time"
_VISIBLE_OPENING = "visible_opening_time"
_VISIBLE_CLOSING = "visible_closing_time"

# Cards and comparisons show full durations first.
ENTRANCE_MOVEMENTS = (_OPENING, _CLOSING, _VISIBLE_OPENING, _VISIBLE_CLOSING)
ENTRANCE_RESETS = ("opening_reset_time", "closing_reset_time")
ENTRANCE_TIMINGS = (*ENTRANCE_MOVEMENTS, *ENTRANCE_RESETS)
EXTENDER_TIMINGS = ("extension_time", "retraction_time", "extension_reset_time", "retraction_reset_time")

# Search groups each direction's full and visible fields together.
TIMING_FIELDS = {
    name: name.removeprefix("normal_")
    for name in (_OPENING, _VISIBLE_OPENING, _CLOSING, _VISIBLE_CLOSING, *ENTRANCE_RESETS, *EXTENDER_TIMINGS)
}


class TimingConvention(StrEnum):
    OLDEST = "oldest"
    MID = "mid"
    NEWEST = "newest"

    @property
    def offset(self) -> int:
        """Game ticks added to the oldest convention's measurement."""
        return {self.OLDEST: 0, self.MID: 3, self.NEWEST: 2}[self]

    @staticmethod
    def convert_ticks(
        ticks: int | None, source: TimingConvention | None, target: TimingConvention | None = None
    ) -> int | None:
        """Translate between conventions, treating an unknown convention as newest."""
        if ticks is None:
            return None
        return ticks + (target or TimingConvention.NEWEST).offset - (source or TimingConvention.NEWEST).offset

    @staticmethod
    def newest_door_timings(values: tuple[int | None, ...], source: TimingConvention | None) -> tuple[int | None, ...]:
        """Normalize the four opening/closing durations, then keep the two directional resets."""
        split = len(ENTRANCE_MOVEMENTS)
        return tuple(TimingConvention.convert_ticks(ticks, source) for ticks in values[:split]) + values[split:]
