"""Persist captured failures and resolve them by the references shown to users.

These tests connect report serialization, PostgreSQL storage, and lookup. Handler invocation
and presentation are covered separately; reports here are recorded directly through the service.
"""

import logging
from collections.abc import AsyncGenerator
from functools import partial
from unittest.mock import create_autospec

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from squid.bootstrap.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.actors import ActingContext, UserActor
from squid.core.diagnostics.application import ErrorReportService
from squid.core.diagnostics.domain import ErrorReportNotFoundError
from squid.core.errors import InternalError
from squid.core.observability import (
    CorrelatedLogBuffer,
    bind_correlation_id,
    correlation_id,
    correlation_reference,
    unbind_correlation_id,
)
from squid.core.permissions.application.services import PermissionService
from squid.core.persistence.base import Base
from tests.support.database import TEST_WORKER

READER = ActingContext.direct(UserActor(account_id=7))
_TABLES = [Base.metadata.tables["error_reports"]]


@pytest.fixture
async def service(
    async_engine: AsyncEngine,
    async_session_factory: async_sessionmaker[AsyncSession],
) -> AsyncGenerator[partial[ErrorReportService]]:
    async with async_engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all, tables=_TABLES)
    try:
        yield partial(
            ErrorReportService,
            permissions=create_autospec(PermissionService, instance=True),
            uow_factory=partial(SqlAlchemyUnitOfWork, async_session_factory, TEST_WORKER),
        )
    finally:
        async with async_engine.begin() as connection:
            await connection.run_sync(Base.metadata.drop_all, tables=list(reversed(_TABLES)))


def _fail() -> None:
    """Raise from a real frame so the stored report includes a traceback."""
    msg = "the connection string is postgres://secret"
    raise InternalError(msg, context={"job_id": 17})


async def test_a_captured_failure_is_readable_by_the_reference_the_user_was_shown(
    service: partial[ErrorReportService],
) -> None:
    token = bind_correlation_id("a1b2c3d4e5f6" + "9" * 20)
    try:
        full = correlation_id()
        shown = correlation_reference(full)
        try:
            _fail()
        except InternalError as error:
            await service(actor=READER.effective).record(
                error,
                correlation_id=full,
                reference=shown,
                surface="application_command",
                origin="records lookup",
                details={"job_id": 17},
                log_tail=("fetching record 17",),
            )
    finally:
        unbind_correlation_id(token)

    from_card, matches = await service(actor=READER.effective).lookup(f"`{shown}`")
    from_header, _ = await service(actor=READER.effective).lookup(full)

    assert from_card.id == from_header.id
    assert matches == 1
    assert from_card.exception_type == "InternalError"
    assert "postgres://secret" in from_card.message
    assert "InternalError" in from_card.traceback
    assert from_card.context == {"job_id": 17}
    assert list(from_card.log_tail) == ["fetching record 17"]


async def test_the_log_buffer_supplies_the_tail_a_report_stores(service: partial[ErrorReportService]) -> None:
    buffer = CorrelatedLogBuffer(max_records=10)
    buffer.setFormatter(logging.Formatter("%(message)s"))
    correlation = "b1b2c3d4e5f6" + "8" * 20

    for step in ("opened the schematic", "resolved the version"):
        record = logging.LogRecord("squid.test", logging.INFO, __file__, 1, step, (), None)
        record.request_id = correlation
        buffer.handle(record)

    msg = "boom"
    error = RuntimeError(msg)
    await service(actor=READER.effective).record(
        error,
        correlation_id=correlation,
        reference=correlation_reference(correlation),
        surface="background_job",
        origin="schematic-jobs",
        log_tail=buffer.drain(correlation),
    )

    report, _ = await service(actor=READER.effective).lookup("b1b2c3d4e5f6")

    assert list(report.log_tail) == ["opened the schematic", "resolved the version"]
    assert report.origin == "schematic-jobs"


async def test_an_unknown_reference_reports_not_found(
    service: partial[ErrorReportService],
) -> None:
    with pytest.raises(ErrorReportNotFoundError):
        await service(actor=READER.effective).lookup("ffffffffffff")
