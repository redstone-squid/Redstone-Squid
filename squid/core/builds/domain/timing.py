"""The timing conventions used in door measurements."""

from enum import StrEnum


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
        return tuple(TimingConvention.convert_ticks(ticks, source) for ticks in values[:4]) + values[4:]
