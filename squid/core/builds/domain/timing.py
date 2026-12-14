"""Build timing fields and the conventions used for entrance movement."""

from enum import StrEnum

ENTRANCE_MOVEMENTS = (
    "normal_opening_time",
    "visible_opening_time",
    "normal_closing_time",
    "visible_closing_time",
)
ENTRANCE_RESETS = ("opening_reset_time", "closing_reset_time")
EXTENDER_TIMINGS = ("extension_time", "retraction_time", "extension_reset_time", "retraction_reset_time")

# Build cards and comparisons show both full durations before the visible ones.
ENTRANCE_TIMINGS = (*sorted(ENTRANCE_MOVEMENTS, key=lambda name: name.startswith("visible_")), *ENTRANCE_RESETS)
TIMING_FIELDS = {
    name: name.removeprefix("normal_") for name in (*ENTRANCE_MOVEMENTS, *ENTRANCE_RESETS, *EXTENDER_TIMINGS)
}
"""Build attributes and their public form and search field names."""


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
