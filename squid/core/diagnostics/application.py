"""Capture unexpected failures and resolve the references users quote back."""

import logging
import traceback
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Protocol
from uuid import uuid4

import anyio
from whenever import Instant

from squid.core.actors import Actor
from squid.core.diagnostics.domain import (
    EVERY_REPORT,
    MAX_REFERENCE_LENGTH,
    ErrorReportDayCount,
    ErrorReportFilters,
    ErrorReportNotFoundError,
)
from squid.core.diagnostics.models import ErrorReport
from squid.core.errors import DatabaseUnavailableError, InvalidStateError, JSONValue, SquidError
from squid.core.i18n import tr
from squid.core.pagination import FIRST_PAGE, Page, PageSelector
from squid.core.permissions.application.services import PermissionService
from squid.core.permissions.domain.catalogue import DIAGNOSTICS_ERROR_CLEAR, DIAGNOSTICS_ERROR_READ
from squid.core.unit_of_work import UnitOfWork, UnitOfWorkFactory

logger = logging.getLogger(__name__)

_PACKAGE = Path(__file__).parents[2]


class ErrorReportRepository(Protocol):
    """Persistence required to store a report and find it again."""

    async def add(self, report: ErrorReport) -> None: ...

    async def find_latest_matching(
        self, reference: str, *, now: Instant, prefix: bool = False
    ) -> ErrorReport | None: ...

    async def count_matching(self, reference: str, *, now: Instant, prefix: bool = False) -> int: ...

    async def page_recent(
        self, *, selector: PageSelector, page_size: int, now: Instant, filters: ErrorReportFilters = EVERY_REPORT
    ) -> Page[ErrorReport]: ...

    async def daily_counts(self, *, now: Instant) -> Sequence[ErrorReportDayCount]:
        """Count unexpired reports by UTC day and surface, oldest day first."""
        ...

    async def purge_expired(self, *, now: Instant) -> int: ...

    async def clear_all(self) -> int: ...


STORE_TIMEOUT_SECONDS = 2.0
"""How long `ErrorReportService.record` may wait to store a report."""


class ErrorReportUnitOfWork(UnitOfWork, Protocol):
    @property
    def error_reports(self) -> ErrorReportRepository: ...


class ErrorReportService:
    """Store failures for later lookup by their public reference or correlation ID.

    The correlation ID connects a failure to its request or operation's logs;
    the short reference is the form shown in user-facing error messages. A report
    stores the traceback, context, and recent logs needed to investigate either.

    `record` logs ordinary capture errors so an error handler can still respond
    to its caller. Cancellation and other BaseException subclasses can propagate.
    Callers redact sensitive details before storing the report.
    """

    def __init__(
        self,
        *,
        uow_factory: UnitOfWorkFactory[ErrorReportUnitOfWork],
        permissions: PermissionService,
        retention_hours: int = 168,
        max_traceback_chars: int = 20000,
        release: str | None = None,
        now: Callable[[], Instant] = Instant.now,
        actor: Actor,
    ) -> None:
        self._actor = actor
        if retention_hours < 1:
            msg = tr(t"diagnostics-error-report-retention = Error report retention must be at least one hour.")
            raise InvalidStateError(msg)
        self._uow_factory = uow_factory
        self._permissions = permissions
        self._retention_hours = retention_hours
        self._max_traceback_chars = max_traceback_chars
        self._release = release
        self._now = now

    async def record(
        self,
        error: BaseException,
        *,
        correlation_id: str,
        reference: str,
        surface: str,
        origin: str,
        details: Mapping[str, JSONValue] | None = None,
        log_tail: Sequence[str] = (),
        work_lost: bool = False,
    ) -> None:
        """Store a failure and log ordinary errors from report creation or persistence.

        A failure to reach the database is not stored, since storing needs the database too.
        Storing waits at most `STORE_TIMEOUT_SECONDS`, so reporting never holds up a response
        for long when the database is slow.
        """
        if isinstance(error, DatabaseUnavailableError):
            return
        try:
            now = self._now()
            report = ErrorReport(
                id=uuid4(),
                correlation_id=correlation_id,
                reference=reference,
                occurred_at=now,
                expires_at=now.add(hours=self._retention_hours),
                surface=surface,
                origin=origin,
                failed_at=self._failed_at(error),
                release=self._release,
                exception_type=type(error).__qualname__,
                message=str(error),
                error_code=error.code if isinstance(error, SquidError) else None,
                traceback=self._format_traceback(error),
                context=dict(details or {}),
                log_tail=list(log_tail),
                work_lost=work_lost,
            )
            with anyio.fail_after(STORE_TIMEOUT_SECONDS):
                async with self._uow_factory() as uow:
                    await uow.error_reports.add(report)
                    await uow.commit()
        except (TimeoutError, DatabaseUnavailableError) as failure:
            # The failure being reported already carries the traceback worth reading.
            logger.warning(
                "Could not store an error report [correlation_id=%s]: %s", correlation_id, type(failure).__name__
            )
        except Exception:
            logger.exception("Could not store an error report [correlation_id=%s]", correlation_id)

    async def lookup(self, reference: str, *, prefix: bool = False) -> tuple[ErrorReport, int]:
        """Return the newest unexpired match and the total number of matches.

        With prefix=True, also accept the start of a correlation ID. Raise
        ErrorReportNotFoundError when no unexpired report matches.
        """
        await self._permissions.require(self._actor, DIAGNOSTICS_ERROR_READ)
        async with self._uow_factory() as uow:
            normalized = self.normalize(reference)
            now = self._now()
            report = await uow.error_reports.find_latest_matching(normalized, now=now, prefix=prefix)
            if report is None:
                raise ErrorReportNotFoundError(context={"reference": normalized})
            matches = await uow.error_reports.count_matching(normalized, now=now, prefix=prefix)
            return report, matches

    async def recent(
        self, *, selector: PageSelector = FIRST_PAGE, page_size: int = 20, filters: ErrorReportFilters = EVERY_REPORT
    ) -> Page[ErrorReport]:
        """Page unexpired reports, newest first."""
        await self._permissions.require(self._actor, DIAGNOSTICS_ERROR_READ)
        now = self._now()
        async with self._uow_factory() as uow:
            return await uow.error_reports.page_recent(selector=selector, page_size=page_size, now=now, filters=filters)

    @property
    def retention_hours(self) -> int:
        """How long a report stays readable after it is stored."""
        return self._retention_hours

    async def daily_counts(self) -> Sequence[ErrorReportDayCount]:
        """Count unexpired reports by UTC day and surface, oldest day first.

        Reports expire after `retention_hours`, so the counts cover that window and its
        oldest day is usually partial.
        """
        await self._permissions.require(self._actor, DIAGNOSTICS_ERROR_READ)
        async with self._uow_factory() as uow:
            return await uow.error_reports.daily_counts(now=self._now())

    async def purge_expired(self) -> int:
        """Delete reports past their retention window."""
        self._actor.require_worker()
        async with self._uow_factory() as uow:
            result = await uow.error_reports.purge_expired(now=self._now())
            await uow.commit()
            return result

    async def clear_all(self) -> int:
        """Delete every report and return the number removed."""
        await self._permissions.require(self._actor, DIAGNOSTICS_ERROR_CLEAR)
        async with self._uow_factory() as uow:
            result = await uow.error_reports.clear_all()
            await uow.commit()
            return result

    @staticmethod
    def normalize(reference: str) -> str:
        """Trim and bound a caller-supplied reference before it reaches a query.

        Users paste references out of Discord, so they arrive wrapped in the backticks the error
        card rendered them in as often as not.
        """
        normalized = reference.strip().strip("`").strip()
        if not normalized:
            raise ErrorReportNotFoundError(context={"reference": reference[:MAX_REFERENCE_LENGTH]})
        return normalized[:MAX_REFERENCE_LENGTH]

    @staticmethod
    def _failed_at(error: BaseException) -> str | None:
        """Locate the deepest `squid` frame, or the deepest frame of any kind if there is none.

        An exception group is located by its first member, since its own frames only show where
        the task group ended.
        """
        while isinstance(error, BaseExceptionGroup):
            error = error.exceptions[0]
        frames = [(frame.f_code, line) for frame, line in traceback.walk_tb(error.__traceback__)]
        if not frames:
            return None
        owned = [frame for frame in frames if Path(frame[0].co_filename).is_relative_to(_PACKAGE)]
        code, line = (owned or frames)[-1]
        path = Path(code.co_filename)
        shown = path.relative_to(_PACKAGE.parent) if owned else Path(*path.parts[-3:])
        return f"{shown.as_posix()}:{line} in {code.co_qualname}"

    def _format_traceback(self, error: BaseException) -> str:
        """Render a traceback, keeping its tail when it has to be cut.

        Keep the frames nearest the failure and the exception message when a
        traceback exceeds max_traceback_chars. Repeated recursion frames at the
        start are less useful. Prefix a truncated trace with an ellipsis.
        """
        rendered = "".join(traceback.format_exception(error))
        if len(rendered) <= self._max_traceback_chars:
            return rendered
        return "...\n" + rendered[-self._max_traceback_chars :]
