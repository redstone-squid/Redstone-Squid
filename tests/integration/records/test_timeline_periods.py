"""Release-specific history can overlap on either axis separately."""

from datetime import UTC, datetime

import pytest
from sqlalchemy.dialects.postgresql import Range
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from squid.core.records.timeline_models import TimelineOutcome, TimelinePeriod, TimelineTitle
from tests.support.record_categories import stored_category


async def test_exclude_conflicting_release_and_time(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    start = datetime(2024, 1, 1, tzinfo=UTC)
    split = datetime(2025, 1, 1, tzinfo=UTC)
    async with migrated_session_factory() as session:
        title = TimelineTitle(
            build_kind="door",
            base_title="fastest",
            category_id=await stored_category(session),
            edition="Java",
            fingerprint=b"x",
        )
        outcome = TimelineOutcome(digest=b"x", payload={})
        session.add_all((title, outcome))
        await session.flush()

        def period(releases: list[Range[int]], during: Range[datetime]) -> TimelinePeriod:
            return TimelinePeriod(title_id=title.id, outcome_id=outcome.id, releases=releases, held_during=during)

        session.add_all(
            (
                period([Range(1, 3), Range(4, 5)], Range(start, split)),
                period([Range(1, 5)], Range(split, None)),
                period([Range(3, 4)], Range(start, split)),
            )
        )
        await session.flush()

        session.add(period([Range(2, 4)], Range(start, None)))
        with pytest.raises(IntegrityError, match="record_timeline_periods_no_overlap"):
            await session.flush()
