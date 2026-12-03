"""Publish release history through PostgreSQL and read both sides of a holder change."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from functools import partial

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from whenever import Instant

from squid.core.pagination import FIRST_PAGE, PageSelector
from squid.core.records.application.computation.release_history import ReleasePeriod
from squid.core.records.domain import BuildKind, RecordCriterion
from squid.core.records.infrastructure.release_timelines import (
    list_release_standings,
    release_outcome_at,
    release_standing,
    replace_release_timelines,
)
from squid.core.records.timeline_models import TimelineOutcome, TimelinePeriod, TimelineTitle
from squid.core.versions.models import Version


async def test_release_timeline_lookup_and_replacement(migrated_session_factory: async_sessionmaker[AsyncSession]):
    async with migrated_session_factory.begin() as session:
        versions = [Version(edition="Java", major_version=42, minor_version=0, patch_number=i) for i in range(3)]
        session.add_all(versions)
        await session.flush()
        first, middle, last = (version.id for version in versions)
        start = datetime(2020, 1, 1, tzinfo=UTC)
        switch = start + timedelta(days=1)
        versions[0].released_at = Instant(switch)
        original = ReleasePeriod(
            edition="Java",
            category_key="category",
            criterion=RecordCriterion.SMALLEST,
            held_from=start,
            held_until=switch,
            releases=((first, first + 1), (last, last + 1)),
            outcome={"holders": [{"build_id": 7}]},
            current=False,
        )
        successor = replace(original, held_from=switch, held_until=None, outcome={"holders": [{"build_id": 10}]})
        live = replace(original, held_from=None, held_until=None, outcome={"holders": [{"build_id": 11}]}, current=True)
        publish = partial(replace_release_timelines, session, BuildKind.DOOR)
        lookup = partial(
            release_outcome_at,
            session,
            kind=BuildKind.DOOR,
            category_key="category",
            criterion=RecordCriterion.SMALLEST,
        )
        await publish([original, successor, live])
        assert await lookup(version_id=first, at=start) is None
        assert await lookup(version_id=last, at=start) == original.outcome
        assert await lookup(version_id=first, at=start - timedelta(seconds=1)) is None
        assert await lookup(version_id=middle, at=start) is None
        assert await lookup(version_id=first, at=switch) == successor.outcome
        assert await lookup(version_id=first) == live.outcome

        list_page = partial(list_release_standings, session, version_id=first, kind=BuildKind.DOOR, page_size=1)
        additional = replace(live, criterion=RecordCriterion.FASTEST)
        await publish([original, successor, live, additional])
        first_page = await list_page(selector=FIRST_PAGE, criterion=None)
        assert first_page.total == 2
        assert first_page.next is not None
        second_page = await list_page(selector=PageSelector(cursor=first_page.next.cursor), criterion=None)
        assert first_page.items[0].title_id != second_page.items[0].title_id
        smallest = await list_page(selector=FIRST_PAGE, criterion=RecordCriterion.SMALLEST)
        assert smallest.total == 1
        shared = smallest.items[0]
        assert shared.outcome == live.outcome
        assert await release_standing(session, title_id=shared.title_id, version_id=middle) is None
        historical = await release_standing(session, title_id=shared.title_id, version_id=last, at=start)
        assert historical is not None
        assert historical.outcome == original.outcome
        current = await release_standing(session, title_id=shared.title_id, version_id=first)
        assert current is not None
        assert [(period.build_ids, period.held_from) for period in current.history] == [((10,), switch)]
        older = await release_standing(session, title_id=shared.title_id, version_id=last)
        assert older is not None
        assert [(period.build_ids, period.held_from) for period in older.history] == [((7,), start), ((10,), switch)]
        await publish([original, successor, live])

        period_ids = (await session.scalars(select(TimelinePeriod.id).order_by(TimelinePeriod.id))).all()
        await publish([live, successor, original])
        assert (await session.scalars(select(TimelinePeriod.id).order_by(TimelinePeriod.id))).all() == period_ids

        # Overlap fails inside the savepoint and restores the entire published title.
        with pytest.raises(IntegrityError, match="record_timeline_periods_no_overlap"):
            async with session.begin_nested():
                await publish([original, replace(successor, held_from=start)])
        assert await lookup(version_id=last, at=start) == original.outcome

        door_title_id = select(TimelineTitle.id).where(
            TimelineTitle.build_kind == BuildKind.DOOR, TimelineTitle.base_title == RecordCriterion.SMALLEST
        )
        original_title_id = await session.scalar(door_title_id)
        await replace_release_timelines(session, BuildKind.UTILITY, [live])
        await publish([])
        assert await lookup(version_id=first) is None
        assert await session.scalar(door_title_id) == original_title_id
        assert await session.scalar(select(func.count()).select_from(TimelineOutcome)) == 1
        await publish([live])
        assert await session.scalar(door_title_id) == original_title_id
        assert await lookup(version_id=first) == live.outcome
        await publish([])
        await replace_release_timelines(session, BuildKind.UTILITY, [])
        assert await session.scalar(select(func.count()).select_from(TimelineOutcome)) == 0
