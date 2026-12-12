"""When the creators finished a build."""

import re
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

    def start(self) -> Instant:
        """The first moment the date covers, in UTC, which is how records compare completion dates."""
        return Instant.from_utc(self.year, 1 if self.month is None else self.month, 1 if self.day is None else self.day)
