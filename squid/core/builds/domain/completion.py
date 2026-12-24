"""When the creators finished a build."""

import re
from calendar import monthrange
from dataclasses import dataclass
from datetime import date
from typing import override

from whenever import Instant

_PARTIAL_DATE = re.compile(r"(\d{4})(?:-(\d{2})(?:-(\d{2}))?)?")


@dataclass(frozen=True, slots=True)
class CompletionDate:
    """A completion date as precisely as anyone knows it: a year, a month or a day.

    Written as an ISO date cut short, such as `2019`, `2019-03` or `2019-03-14`.
    """

    year: int
    month: int | None = None
    day: int | None = None

    @classmethod
    def parse(cls, text: str | None) -> CompletionDate | None:
        """Read an ISO date cut short, or None for any other text, such as older free-text notes."""
        match = _PARTIAL_DATE.fullmatch((text or "").strip())
        if match is None:
            return None
        year, month, day = (int(part) if part else None for part in match.groups())
        assert year is not None
        try:
            date(year, 1 if month is None else month, 1 if day is None else day)
        except ValueError:
            return None
        return cls(year, month, day)

    @override
    def __str__(self) -> str:
        parts = [f"{self.year:04}", *(f"{part:02}" for part in (self.month, self.day) if part is not None)]
        return "-".join(parts)

    def latest(self) -> Instant:
        """When the build was provably finished, in UTC, which is how records compare completion dates.

        A year or month counts from its last second, so a more specific date within it is earlier.
        A day counts from its start.
        """
        if self.month is not None and self.day is not None:
            return Instant.from_utc(self.year, self.month, self.day)
        month = self.month or 12
        return Instant.from_utc(self.year, month, monthrange(self.year, month)[1], hour=23, minute=59, second=59)
