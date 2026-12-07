"""Record captured error reports instead of storing them."""

from collections.abc import Mapping, Sequence
from typing import override

from squid.core.diagnostics.application import ErrorReportService
from squid.core.errors import JSONValue


class RecordingReports(ErrorReportService):
    """Stand-in for the error report service, optionally a failing one."""

    def __init__(self, *, failing: bool = False) -> None:
        self.calls: list[dict[str, object]] = []
        self._failing = failing

    @override
    async def record(
        self,
        error: BaseException,
        *,
        correlation_id: str,
        reference: str,
        surface: str,
        origin: str | None = None,
        details: Mapping[str, JSONValue] | None = None,
        log_tail: Sequence[str] = (),
        work_lost: bool = False,
    ) -> None:
        if self._failing:
            msg = "the database is down"
            raise RuntimeError(msg)
        self.calls.append(
            {
                "error": error,
                "correlation_id": correlation_id,
                "reference": reference,
                "surface": surface,
                "origin": origin,
                "context": details,
                "log_tail": log_tail,
                "work_lost": work_lost,
            }
        )
