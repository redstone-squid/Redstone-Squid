"""Publish release history through PostgreSQL and read both sides of a holder change."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from functools import partial

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from whenever import Instant

from squid.core.records.application.computation.release_history import ReleasePeriod
from squid.core.records.domain import BuildKind, RecordCriterion
from squid.core.records.infrastructure.release_timelines import release_outcome_at, replace_release_timelines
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
            outcome={"holders": [7]},
            current=False,
        )
        successor = replace(original, held_from=switch, held_until=None, outcome={"holders": [10]})
        live = replace(original, held_from=None, held_until=None, outcome={"holders": [11]}, current=True)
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

        period_ids = (await session.scalars(select(TimelinePeriod.id).order_by(TimelinePeriod.id))).all()
        await publish([live, successor, original])
        assert (await session.scalars(select(TimelinePeriod.id).order_by(TimelinePeriod.id))).all() == period_ids

        # Overlap fails inside the savepoint and restores the entire published title.
        with pytest.raises(IntegrityError, match="record_timeline_periods_no_overlap"):
            async with session.begin_nested():
                await publish([original, replace(successor, held_from=start)])
        assert await lookup(version_id=last, at=start) == original.outcome

        door_title_id = select(TimelineTitle.id).where(TimelineTitle.build_kind == BuildKind.DOOR)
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
