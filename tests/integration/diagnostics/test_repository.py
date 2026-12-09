"""Integration coverage for storing error reports and resolving quoted references."""

from collections.abc import AsyncGenerator
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker
from whenever import Date, Instant

from squid.bootstrap.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.diagnostics.domain import ErrorReportDayCount, ErrorReportFilters
from squid.core.diagnostics.infrastructure.repository import PostgresErrorReportRepository
from squid.core.diagnostics.models import ErrorReport
from squid.core.errors import ErrorCode
from squid.core.pagination import FIRST_PAGE, PageSelector
from squid.core.persistence.base import Base
from tests.support.database import TEST_WORKER

_TABLES = [Base.metadata.tables["error_reports"]]

NOW = Instant.from_utc(2026, 8, 17, 12, 0, 0)


@pytest.fixture
async def error_report_tables(async_engine: AsyncEngine) -> AsyncGenerator[None]:
    async with async_engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all, tables=_TABLES)
    try:
        yield
    finally:
        async with async_engine.begin() as connection:
            await connection.run_sync(Base.metadata.drop_all, tables=list(reversed(_TABLES)))


@pytest.fixture
async def repository(
    error_report_tables: None,
    async_session_factory: async_sessionmaker[AsyncSession],
) -> AsyncGenerator[PostgresErrorReportRepository]:
    async with SqlAlchemyUnitOfWork(async_session_factory, TEST_WORKER) as uow:
        yield uow.error_reports


def make_report(
    *,
    correlation_id: str,
    occurred_at: Instant = NOW,
    expires_at: Instant | None = None,
    error_code: ErrorCode | None = ErrorCode.INTERNAL_ERROR,
    surface: str = "application_command",
) -> ErrorReport:
    return ErrorReport(
        id=uuid4(),
        correlation_id=correlation_id,
        reference=correlation_id[:12],
        occurred_at=occurred_at,
        expires_at=expires_at if expires_at is not None else occurred_at.add(hours=168),
        surface=surface,
        origin="records lookup",
        exception_type="RuntimeError",
        message="boom",
        error_code=error_code,
        traceback="Traceback (most recent call last):\n  RuntimeError: boom\n",
        context={"channel_id": 4, "nested": {"ok": True}},
        log_tail=["first", "second"],
    )


async def test_round_trips_every_field(
    error_report_tables: None, async_session_factory: async_sessionmaker[AsyncSession]
) -> None:
    stored = make_report(correlation_id="a" * 32)

    async with SqlAlchemyUnitOfWork(async_session_factory, TEST_WORKER) as uow:
        await uow.error_reports.add(stored)
        await uow.commit()
    async with SqlAlchemyUnitOfWork(async_session_factory, TEST_WORKER) as uow:
        found = await uow.error_reports.find_latest_matching("a" * 12, now=NOW)

    assert found is not None
    assert found.id == stored.id
    assert found.correlation_id == "a" * 32
    assert found.reference == "a" * 12
    assert found.surface == "application_command"
    assert found.origin == "records lookup"
    assert found.error_code is ErrorCode.INTERNAL_ERROR
    assert found.context == {"channel_id": 4, "nested": {"ok": True}}
    assert list(found.log_tail) == ["first", "second"]
    assert found.occurred_at == NOW


async def test_resolves_the_short_reference_and_the_full_correlation_id(
    repository: PostgresErrorReportRepository,
) -> None:
    """A moderator quotes what Discord showed; an operator quotes a Request-Id header."""
    await repository.add(make_report(correlation_id="b" * 32))

    from_card = await repository.find_latest_matching("b" * 12, now=NOW)
    from_header = await repository.find_latest_matching("b" * 32, now=NOW)

    assert from_card is not None
    assert from_header is not None
    assert from_card.id == from_header.id


async def test_find_returns_the_newest_of_several_sharing_a_reference(
    repository: PostgresErrorReportRepository,
) -> None:
    older = make_report(correlation_id="c" * 12 + "1" * 20, occurred_at=NOW.subtract(hours=2))
    newer = make_report(correlation_id="c" * 12 + "2" * 20, occurred_at=NOW.subtract(hours=1))
    await repository.add(older)
    await repository.add(newer)

    found = await repository.find_latest_matching("c" * 12, now=NOW)

    assert found is not None
    assert found.id == newer.id
    assert await repository.count_matching("c" * 12, now=NOW) == 2


async def test_prefix_lookup_matches_literal_starts_of_correlation_ids(
    repository: PostgresErrorReportRepository,
) -> None:
    older = make_report(correlation_id="request_%/older", occurred_at=NOW.subtract(hours=2))
    newer = make_report(correlation_id="request_%/newer", occurred_at=NOW.subtract(hours=1))
    for report in (older, newer, make_report(correlation_id="request_A/newest")):
        await repository.add(report)

    prefix = "request_%/"
    assert await repository.find_latest_matching(prefix, now=NOW) is None
    found = await repository.find_latest_matching(prefix, now=NOW, prefix=True)
    assert found is not None
    assert found.id == newer.id
    assert await repository.count_matching(prefix, now=NOW, prefix=True) == 2
    assert await repository.find_latest_matching("%/newer", now=NOW, prefix=True) is None


async def test_expired_reports_are_invisible_and_purgeable(repository: PostgresErrorReportRepository) -> None:
    expired = make_report(correlation_id="d" * 32, expires_at=NOW.subtract(minutes=1))
    live = make_report(correlation_id="e" * 32, expires_at=NOW.add(hours=1))
    await repository.add(expired)
    await repository.add(live)

    assert await repository.find_latest_matching("d" * 12, now=NOW) is None
    assert await repository.purge_expired(now=NOW) == 1
    assert await repository.find_latest_matching("e" * 12, now=NOW) is not None


async def test_list_recent_is_newest_first_and_bounded(repository: PostgresErrorReportRepository) -> None:
    for index in range(3):
        await repository.add(
            make_report(correlation_id=str(index) * 32, occurred_at=NOW.subtract(hours=index)),
        )

    recent = await repository.page_recent(selector=FIRST_PAGE, page_size=2, now=NOW)
    rest = await repository.page_recent(selector=PageSelector(offset=2), page_size=2, now=NOW)

    assert [report.correlation_id for report in recent.items] == ["0" * 32, "1" * 32]
    assert [report.correlation_id for report in rest.items] == ["2" * 32]
    assert recent.total == 3


async def test_filters_narrow_the_listing_and_its_total(repository: PostgresErrorReportRepository) -> None:
    await repository.add(make_report(correlation_id="a" * 32, surface="route", occurred_at=NOW.subtract(hours=1)))
    await repository.add(make_report(correlation_id="b" * 32, surface="route", error_code=None))
    await repository.add(make_report(correlation_id="c" * 32, occurred_at=NOW.subtract(hours=30)))
    window = ErrorReportFilters(occurred_after=NOW.subtract(hours=2), occurred_before=NOW)

    route = ErrorReportFilters(surfaces=("route",), error_codes=(ErrorCode.INTERNAL_ERROR,))
    listed = await repository.page_recent(selector=FIRST_PAGE, page_size=5, now=NOW, filters=route)

    assert [report.correlation_id for report in listed.items] == ["a" * 32]
    assert await repository.count_recent(now=NOW, filters=route) == 1
    # The upper bound is exclusive, so a report at exactly NOW falls outside the window.
    assert await repository.count_recent(now=NOW, filters=window) == 1


async def test_daily_counts_group_unexpired_reports_by_utc_day_and_surface(
    repository: PostgresErrorReportRepository,
) -> None:
    await repository.add(make_report(correlation_id="a" * 32, surface="route"))
    await repository.add(make_report(correlation_id="b" * 32, surface="route", occurred_at=NOW.subtract(hours=1)))
    await repository.add(make_report(correlation_id="c" * 32, occurred_at=NOW.subtract(hours=13)))
    await repository.add(make_report(correlation_id="d" * 32, expires_at=NOW))

    assert await repository.daily_counts(now=NOW) == [
        ErrorReportDayCount(day=Date(2026, 8, 16), surface="application_command", count=1),
        ErrorReportDayCount(day=Date(2026, 8, 17), surface="route", count=2),
    ]


async def test_report_cursors_walk_through_reports_that_share_a_time(
    repository: PostgresErrorReportRepository,
) -> None:
    for index, hours in enumerate((0, 1, 1, 1, 2)):
        await repository.add(make_report(correlation_id=str(index) * 32, occurred_at=NOW.subtract(hours=hours)))
    display = [report.id for report in (await repository.page_recent(selector=FIRST_PAGE, page_size=5, now=NOW)).items]

    walked = []
    page = await repository.page_recent(selector=FIRST_PAGE, page_size=1, now=NOW)
    while True:
        walked.extend(report.id for report in page.items)
        if page.next is None:
            break
        page = await repository.page_recent(selector=page.next.selector(), page_size=1, now=NOW)

    assert walked == display


async def test_a_cursor_continues_after_its_report_expires(repository: PostgresErrorReportRepository) -> None:
    await repository.add(make_report(correlation_id="0" * 32, expires_at=NOW.add(minutes=30)))
    for index in (1, 2):
        await repository.add(make_report(correlation_id=str(index) * 32, occurred_at=NOW.subtract(hours=index)))
    first = await repository.page_recent(selector=FIRST_PAGE, page_size=1, now=NOW)
    assert first.next is not None

    later = await repository.page_recent(selector=first.next.selector(), page_size=5, now=NOW.add(hours=1))

    assert [report.correlation_id for report in later.items] == ["1" * 32, "2" * 32]


async def test_a_report_with_no_error_code_round_trips(repository: PostgresErrorReportRepository) -> None:
    """Unexpected exceptions may have no application error code."""
    await repository.add(make_report(correlation_id="f" * 32, error_code=None))

    found = await repository.find_latest_matching("f" * 12, now=NOW)

    assert found is not None
    assert found.error_code is None
