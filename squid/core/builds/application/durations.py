"""Show build timings, which are stored as game ticks, in the unit that reads best."""

from collections.abc import Iterable
from decimal import Decimal
from enum import StrEnum

from squid_i18n import NUMBER, Text, tr

TICKS_PER_SECOND = 20


class TimeUnit(StrEnum):
    GAME_TICKS = "game_ticks"
    SECONDS = "seconds"

    @classmethod
    def for_timings(cls, ticks: Iterable[float | None]) -> TimeUnit:
        """Choose one unit for timings shown together, such as a build's opening and closing.

        Redstone builders compare short timings tick by tick, so game ticks are the default.
        Once any timing is longer than three seconds, all of them switch to seconds. One unit
        for the group keeps values comparable at a glance.
        """
        longest = max((value for value in ticks if value is not None), default=0)
        return cls.SECONDS if longest > 3 * TICKS_PER_SECOND else cls.GAME_TICKS

    def text(self, ticks: float) -> Text:
        """Format a timing in this unit. Seconds are exact, since a tick is 0.05 s."""
        if self is TimeUnit.SECONDS:
            seconds = Decimal(ticks) / TICKS_PER_SECOND
            return tr(t"build-duration-seconds = {NUMBER(seconds, maximum_fraction_digits=2)} s")
        return tr(t"build-duration-game-ticks = {NUMBER(ticks)} gt")
