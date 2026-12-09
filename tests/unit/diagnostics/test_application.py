"""Error report capture and reference resolution."""

from collections.abc import Sequence
from copy import deepcopy
from dataclasses import replace
from functools import partial
from typing import override
from unittest.mock import Mock, create_autospec

import anyio
import pytest
from whenever import Instant

from squid.core.actors import ActingContext, UserActor
from squid.core.diagnostics import application
from squid.core.diagnostics.application import ErrorReportService
from squid.core.diagnostics.domain import (
    EVERY_REPORT,
    ErrorReportDayCount,
    ErrorReportFilters,
    ErrorReportNotFoundError,
)
from squid.core.diagnostics.models import ErrorReport
from squid.core.errors import AuthorizationError, DatabaseUnavailableError, ErrorCode, InvalidStateError
from squid.core.pagination import Page, PageSelector, offset_page
from squid.core.permissions.application.services import PermissionService
from squid.core.permissions.domain.catalogue import DIAGNOSTICS_ERROR_CLEAR
from squid.core.records.errors import RecordNotFoundError
from tests.support.unit_of_work import CommittedState, FakeUnitOfWork

READER = ActingContext.direct(UserActor(account_id=7))
FROZEN = Instant.from_utc(2026, 8, 17, 12, 0, 0)


class FakeRepository:
    """In-memory stand-in that can also be told to fail."""

    def __init__(self, *, failing: bool = False, delay: float = 0) -> None:
        self.saved: list[ErrorReport] = []
        self._failing = failing
        self._delay = delay

    async def add(self, report: ErrorReport) -> None:
        if self._failing:
            msg = "the database is down"
            raise RuntimeError(msg)
        await anyio.sleep(self._delay)
        self.saved.append(report)

    async def find_latest_matching(self, reference: str, *, now: Instant, prefix: bool = False) -> ErrorReport | None:
        matches = self._matching(reference, now, prefix=prefix)
        return matches[0] if matches else None

    async def count_matching(self, reference: str, *, now: Instant, prefix: bool = False) -> int:
        return len(self._matching(reference, now, prefix=prefix))

    async def page_recent(
        self, *, selector: PageSelector, page_size: int, now: Instant, filters: ErrorReportFilters = EVERY_REPORT
    ) -> Page[ErrorReport]:
        newest_first = sorted(self._unexpired(now, filters), key=lambda report: report.occurred_at, reverse=True)
        return offset_page(newest_first, offset=selector.offset, page_size=page_size)

    async def daily_counts(self, *, now: Instant) -> Sequence[ErrorReportDayCount]:
        return ()

    def _unexpired(self, now: Instant, filters: ErrorReportFilters) -> list[ErrorReport]:
        return [
            report
            for report in self.saved
            if report.expires_at > now and (report.work_lost or not filters.work_lost_only)
        ]

    async def purge_expired(self, *, now: Instant) -> int:
        expired = [report for report in self.saved if report.expires_at <= now]
        self.saved = [report for report in self.saved if report.expires_at > now]
        return len(expired)

    async def clear_all(self) -> int:
        cleared = len(self.saved)
        self.saved = []
        return cleared

    def _matching(self, reference: str, now: Instant, *, prefix: bool) -> list[ErrorReport]:
        return [
            report
            for report in self.saved
            if report.expires_at > now
            and (
                reference in (report.reference, report.correlation_id)
                or (prefix and report.correlation_id.startswith(reference))
            )
        ]


class FakeErrorReportUnitOfWork(FakeUnitOfWork[FakeRepository]):
    @property
    def error_reports(self) -> FakeRepository:
        return self.state


def _copy_repository(repository: FakeRepository) -> FakeRepository:
    copied = FakeRepository(failing=repository._failing, delay=repository._delay)
    copied.saved = [
        replace(report, context=deepcopy(report.context), log_tail=list(report.log_tail)) for report in repository.saved
    ]
    return copied


def _state(*, failing: bool = False, delay: float = 0) -> CommittedState[FakeRepository]:
    return CommittedState(FakeRepository(failing=failing, delay=delay), clone=_copy_repository)


def build_service(
    repository: CommittedState[FakeRepository],
    *,
    retention_hours: int = 168,
    max_traceback_chars: int = 20000,
) -> partial[ErrorReportService]:
    return partial(
        ErrorReportService,
        permissions=create_autospec(PermissionService, instance=True),
        uow_factory=partial(FakeErrorReportUnitOfWork, repository),
        retention_hours=retention_hours,
        max_traceback_chars=max_traceback_chars,
        now=lambda: FROZEN,
    )


def _throw(error: Exception) -> None:
    raise error


def raised(error: Exception) -> Exception:
    """Attach a real traceback to the supplied exception."""
    try:
        _throw(error)
    except Exception as caught:
        return caught
    msg = "the helper must have raised"
    raise AssertionError(msg)


async def test_record_captures_the_traceback_and_classification() -> None:
    repository = _state()
    service = build_service(repository)

    await service(actor=READER.effective).record(
        raised(RecordNotFoundError(record_id=7)),
        correlation_id="a" * 32,
        reference="a" * 12,
        surface="application_command",
        origin="records lookup",
        details={"channel_id": 4},
        log_tail=("first", "second"),
    )

    (report,) = repository.value.saved
    assert report.correlation_id == "a" * 32
    assert report.reference == "a" * 12
    assert report.exception_type == "RecordNotFoundError"
    assert report.error_code == ErrorCode.RECORD_NOT_FOUND
    assert report.origin == "records lookup"
    assert report.context == {"channel_id": 4}
    assert report.log_tail == ["first", "second"]
    assert "RecordNotFoundError" in report.traceback
    assert report.expires_at == FROZEN.add(hours=168)


async def test_record_swallows_a_storage_failure(caplog: pytest.LogCaptureFixture) -> None:
    """A diagnostic write failure must not interrupt the caller's handling of the original error."""
    service = build_service(_state(failing=True))

    with caplog.at_level("ERROR"):
        await service(actor=READER.effective).record(
            raised(RuntimeError("boom")), correlation_id="c" * 32, reference="c" * 12, surface="http"
        )

    assert "Could not store an error report" in caplog.text


async def test_record_skips_a_database_outage_it_could_not_store(caplog: pytest.LogCaptureFixture) -> None:
    """Storing needs the database, so trying would only wait on the same exhausted pool."""
    repository = _state()

    await build_service(repository)(actor=READER.effective).record(
        raised(DatabaseUnavailableError()), correlation_id="d" * 32, reference="d" * 12, surface="http"
    )

    assert repository.value.saved == []
    assert caplog.records == []


async def test_record_gives_up_on_a_slow_store_in_one_line(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(application, "STORE_TIMEOUT_SECONDS", 0.01)
    repository = _state(delay=1)

    with anyio.fail_after(0.5):
        await build_service(repository)(actor=READER.effective).record(
            raised(RuntimeError("boom")), correlation_id="e" * 32, reference="e" * 12, surface="http"
        )

    assert repository.value.saved == []
    (logged,) = caplog.records
    assert logged.getMessage() == f"Could not store an error report [correlation_id={'e' * 32}]: TimeoutError"
    assert logged.exc_info is None


async def test_record_truncates_a_runaway_traceback_from_the_front() -> None:
    """The frames nearest the failure are the ones worth reading."""
    repository = _state()
    service = build_service(repository, max_traceback_chars=200)

    def recurse(depth: int) -> None:
        if depth == 0:
            msg = "bottom"
            raise RuntimeError(msg)
        recurse(depth - 1)

    try:
        recurse(50)
    except RuntimeError as error:
        await service(actor=READER.effective).record(
            error, correlation_id="d" * 32, reference="d" * 12, surface="worker"
        )

    (report,) = repository.value.saved
    assert len(report.traceback) <= 204
    assert report.traceback.startswith("...\n")
    assert "RuntimeError: bottom" in report.traceback


async def test_lookup_resolves_either_width_of_the_reference() -> None:
    repository = _state()
    service = build_service(repository)
    await service(actor=READER.effective).record(
        raised(RuntimeError("boom")), correlation_id="e" * 32, reference="e" * 12, surface="http"
    )

    from_card, _ = await service(actor=READER.effective).lookup("e" * 12)
    from_header, _ = await service(actor=READER.effective).lookup("e" * 32)

    assert from_card.id == from_header.id


async def test_lookup_strips_the_backticks_the_error_card_rendered() -> None:
    repository = _state()
    service = build_service(repository)
    await service(actor=READER.effective).record(
        raised(RuntimeError("boom")), correlation_id="f" * 32, reference="f" * 12, surface="http"
    )

    report, _ = await service(actor=READER.effective).lookup(f"  `{'f' * 12}` ")

    assert report.reference == "f" * 12


async def test_lookup_reports_how_many_share_a_reference() -> None:
    """Different correlation IDs can share the short reference shown to a moderator."""
    repository = _state()
    service = build_service(repository)
    for correlation in ("1" * 12 + "a" * 20, "1" * 12 + "b" * 20):
        await service(actor=READER.effective).record(
            raised(RuntimeError("boom")), correlation_id=correlation, reference="1" * 12, surface="http"
        )

    _, matches = await service(actor=READER.effective).lookup("1" * 12)

    assert matches == 2


async def test_lookup_rejects_an_unknown_reference() -> None:
    service = build_service(_state())

    with pytest.raises(ErrorReportNotFoundError):
        await service(actor=READER.effective).lookup("0" * 12)


async def test_lookup_rejects_an_empty_reference() -> None:
    service = build_service(_state())

    with pytest.raises(ErrorReportNotFoundError):
        await service(actor=READER.effective).lookup("  ``  ")


async def test_clear_all_deletes_every_report_expired_or_not() -> None:
    repository = _state()
    service = build_service(repository)
    await service(actor=READER.effective).record(
        raised(RuntimeError("boom")), correlation_id="a" * 32, reference="a" * 12, surface="http"
    )
    await service(actor=READER.effective).record(
        raised(RuntimeError("boom")), correlation_id="b" * 32, reference="b" * 12, surface="http"
    )

    deleted = await service(actor=READER.effective).clear_all()

    assert deleted == 2
    assert repository.value.saved == []


async def test_retention_must_be_at_least_an_hour() -> None:
    with pytest.raises(InvalidStateError, match="at least one hour"):
        build_service(_state(), retention_hours=0)(actor=READER.effective)


async def test_record_swallows_commit_failure_without_publishing_state(caplog: pytest.LogCaptureFixture) -> None:
    class FailingCommit(FakeErrorReportUnitOfWork):
        @override
        async def commit(self) -> None:
            raise RuntimeError("commit failed")

    committed = _state()
    service = ErrorReportService(
        permissions=create_autospec(PermissionService, instance=True),
        uow_factory=partial(FailingCommit, committed),
        now=lambda: FROZEN,
        actor=READER.effective,
    )
    with caplog.at_level("ERROR"):
        await service.record(RuntimeError("original"), correlation_id="a" * 32, reference="a" * 12, surface="http")
    assert committed.value.saved == []
    assert "commit failed" in caplog.text


async def test_core_clear_requires_authority_before_opening_the_report_transaction() -> None:
    permissions = create_autospec(PermissionService, instance=True)
    permissions.require.side_effect = AuthorizationError
    factory = Mock()
    service = ErrorReportService(permissions=permissions, uow_factory=factory, actor=READER.effective)
    with pytest.raises(AuthorizationError):
        await service.clear_all()
    permissions.require.assert_awaited_once_with(READER.effective, DIAGNOSTICS_ERROR_CLEAR)
    factory.assert_not_called()
