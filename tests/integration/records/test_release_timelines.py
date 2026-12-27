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
from squid.core.records.application.read_models import RecordListFilters
from squid.core.records.application.results import RecordHolder, RecordOutcome
from squid.core.records.domain import BuildKind, RecordCriterion
from squid.core.records.domain.categories import CategoryIdentity, DoorShape, ExtenderShape
from squid.core.records.domain.events import RecordChange, RecordChangeKind
from squid.core.records.domain.frontier import FrontierPoint, FrontierResolution
from squid.core.records.infrastructure.categories import category_ids
from squid.core.records.infrastructure.queries import PostgresRecordQueries
from squid.core.records.infrastructure.reads import (
    release_outcome_at,
    release_runs,
    title_result,
)
from squid.core.records.infrastructure.release_timelines import replace_release_timelines
from squid.core.records.models import (
    ComputationRun,
    RulesRevision,
)
from squid.core.records.timeline_models import (
    TimelineHeadline,
    TimelineOutcome,
    TimelineOutcomeBuild,
    TimelinePeriod,
    TimelineTitle,
)
from squid.core.versions.models import Version


async def test_release_timeline_lookup_and_replacement(migrated_session_factory: async_sessionmaker[AsyncSession]):
    async with migrated_session_factory.begin() as session:
        versions = [Version(edition="Java", label=f"42.0.{i}", sort_order=420000 + i) for i in range(3)]
        session.add_all(versions)
        await session.flush()
        first, middle, last = (version.id for version in versions)
        start = datetime(2020, 1, 1, tzinfo=UTC)
        switch = start + timedelta(days=1)
        versions[0].released_at = Instant(switch)
        original = ReleasePeriod(
            category=CategoryIdentity(DoorShape("2x3", "Trapdoor")),
            criterion=RecordCriterion.SMALLEST,
            held_from=start,
            held_until=switch,
            releases=((first, first + 1), (last, last + 1)),
            outcome=RecordOutcome((RecordHolder(7, {}),)),
            current=False,
        )
        successor = replace(original, held_from=switch, held_until=None, outcome=RecordOutcome((RecordHolder(10, {}),)))
        live = replace(
            original, held_from=None, held_until=None, outcome=RecordOutcome((RecordHolder(11, {}),)), current=True
        )
        publish = partial(replace_release_timelines, session, BuildKind.DOOR)
        lookup = partial(
            release_outcome_at,
            session,
            category=original.category,
            criterion=RecordCriterion.SMALLEST,
        )
        await publish([original, successor, live])
        assert await lookup(version_id=first, at=start) is None
        assert await lookup(version_id=last, at=start) == original.outcome
        assert await lookup(version_id=first, at=start - timedelta(seconds=1)) is None
        assert await lookup(version_id=middle, at=start) is None
        assert await lookup(version_id=first, at=switch) == successor.outcome
        assert await lookup(version_id=first) == live.outcome

        listings = PostgresRecordQueries(lambda: session)
        filters = RecordListFilters(edition="Java", version=versions[0].label)
        releases = await listings.list_releases()
        assert (await listings.record_category_choices(filters=filters)).criteria == (RecordCriterion.SMALLEST,)
        retirement = await session.begin_nested()
        await publish([])
        assert (await listings.record_category_choices(filters=filters)).criteria == ()
        assert all(not edition.releases for edition in await listings.list_releases())
        await retirement.rollback()
        assert await listings.list_releases() == releases
        assert (await listings.record_category_choices(filters=filters)).criteria == (RecordCriterion.SMALLEST,)

        additional = replace(
            live,
            criterion=RecordCriterion.FRONTIER,
            outcome=RecordOutcome(
                (RecordHolder(11, {}),), frontier=FrontierResolution((FrontierPoint(30, (2,), (11,), ()),))
            ),
        )
        await publish([original, successor, live, additional])
        live_title = await session.scalar(
            select(TimelineTitle.id).where(TimelineTitle.base_title == RecordCriterion.SMALLEST.value)
        )
        assert live_title is not None
        runs = await release_runs(session, live_title)
        assert [([r.version_id for r in run.releases], run.holder_build_ids) for run in runs] == [
            ([last], (11,)),
            ([first], (11,)),
        ]
        read = partial(title_result, session, title_id=live_title)
        unheld = await read(version=versions[1].label)
        assert unheld is not None
        assert (unheld.holder_build_ids, unheld.history, unheld.retired_at) == ((), (), None)
        assert await read(version="java-server") is None
        historical = await read(version=str(last), at=start)
        assert historical is not None
        assert historical.outcome == original.outcome
        current = await read(version=str(first))
        assert current is not None
        assert [(period.build_ids, period.held_from) for period in current.history] == [((10,), switch)]
        older = await read(version=str(last))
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
        extender = replace(live, category=CategoryIdentity(ExtenderShape(3, "Horizontal")))
        await replace_release_timelines(session, BuildKind.EXTENDER, [extender])
        await publish([])
        assert await lookup(version_id=first) is None
        assert await session.scalar(door_title_id) == original_title_id
        assert await session.scalar(select(func.count()).select_from(TimelineOutcome)) == 1
        await publish([live])
        assert await session.scalar(door_title_id) == original_title_id
        assert await lookup(version_id=first) == live.outcome
        await publish([])
        await replace_release_timelines(session, BuildKind.EXTENDER, [])
        assert await session.scalar(select(func.count()).select_from(TimelineOutcome)) == 0


async def test_all_time_result_shares_the_title_without_covering_releases(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with migrated_session_factory.begin() as session:
        version = Version(edition="Java", label="42.0.0", sort_order=4200000)
        session.add(version)
        await session.flush()
        release = ReleasePeriod(
            category=CategoryIdentity(DoorShape("2x2", "Door")),
            criterion=RecordCriterion.SMALLEST,
            held_from=None,
            held_until=None,
            releases=((version.id, version.id + 1),),
            outcome=RecordOutcome((RecordHolder(7, {}),)),
            current=True,
        )
        all_time = replace(release, releases=None, outcome=RecordOutcome((RecordHolder(8, {}),)))
        publish = partial(replace_release_timelines, session, BuildKind.DOOR)
        await publish([replace(release, outcome=RecordOutcome((RecordHolder(9, {}),)))])
        title_id = await session.scalar(select(TimelineTitle.id))
        assert title_id is not None
        changes = await publish([release, all_time], restore_all_time=True)
        assert changes == (
            RecordChange(title_id, RecordChangeKind.HOLDERS_CHANGED, (9,), (7,), releases=(version.id,)),
        )
        assert (await session.scalars(select(TimelineTitle.id))).all() == [title_id]
        outcome = await release_outcome_at(
            session,
            category=release.category,
            criterion=release.criterion,
            version_id=version.id,
        )
        assert outcome == release.outcome
        result = await title_result(session, title_id=title_id, version="all_time")
        assert result is not None
        assert (result.version_id, result.holder_build_ids) == (None, (8,))
        indexed = await session.execute(select(TimelineOutcomeBuild.build_id, TimelineOutcomeBuild.tied))
        assert set(indexed) == {(7, False), (8, False)}
        with pytest.raises(IntegrityError, match="record_timeline_current_all_time_key"):
            async with session.begin_nested():
                await publish([release, all_time, replace(all_time, outcome=RecordOutcome())])


async def test_changes_group_releases_and_compare_new_releases_with_their_neighbour(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with migrated_session_factory.begin() as session:
        versions = [Version(edition="Java", label=f"43.0.{i}", sort_order=430000 + i) for i in range(4)]
        rules = RulesRevision(rules_source_digest="changes", ranking_version="1", title_format_version="1")
        session.add_all((*versions, rules))
        await session.flush()
        v1, v2, v3, v4 = (version.id for version in versions)
        # A run archives each publication, which tells a revival from a first appearance.
        run = ComputationRun(rules_revision_id=rules.id, build_kind=BuildKind.DOOR, input_generation=0)
        session.add(run)
        await session.flush()
        held = ReleasePeriod(
            category=CategoryIdentity(DoorShape("3x3", "Door")),
            criterion=RecordCriterion.SMALLEST,
            held_from=None,
            held_until=None,
            releases=None,
            outcome=RecordOutcome((RecordHolder(7, {}),)),
            current=True,
        )
        publish = partial(replace_release_timelines, session, BuildKind.DOOR, run=run)
        (appeared, at_releases) = await publish([held, replace(held, releases=((v1, v2 + 1),))])
        title_id = appeared.record_id
        assert (appeared.kind, appeared.releases, appeared.holder_ids) == (RecordChangeKind.APPEARED, None, (7,))
        assert (at_releases.kind, at_releases.releases) == (RecordChangeKind.APPEARED, (v1, v2))

        # The new release v3 starts out held by 9 like v2, so both report one change from 7.
        taken = replace(held, outcome=RecordOutcome((RecordHolder(9, {}),)))
        changes = await publish(
            [held, replace(held, releases=((v1, v1 + 1),)), replace(taken, releases=((v2, v3 + 1),))]
        )
        assert changes == (RecordChange(title_id, RecordChangeKind.HOLDERS_CHANGED, (7,), (9,), releases=(v2, v3)),)
        # A new release whose holders match its neighbour changes nothing.
        assert (
            await publish([held, replace(held, releases=((v1, v1 + 1),)), replace(taken, releases=((v2, v4 + 1),))])
            == ()
        )

        retired = await publish([])
        assert {(change.kind, change.releases, change.previous_holder_ids) for change in retired} == {
            (RecordChangeKind.RETIRED, None, (7,)),
            (RecordChangeKind.RETIRED, (v1,), (7,)),
            (RecordChangeKind.RETIRED, (v2, v3, v4), (9,)),
        }
        (revived, *_) = await publish([held])
        assert (revived.kind, revived.releases) == (RecordChangeKind.REVIVED, None)


async def test_losing_a_broader_record_makes_a_narrower_one_a_headline(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with migrated_session_factory.begin() as session:
        broad = CategoryIdentity(DoorShape("3x3", "Door"))
        narrow = replace(broad, restriction_ids=(5,))
        held = ReleasePeriod(
            category=broad,
            criterion=RecordCriterion.SMALLEST,
            held_from=None,
            held_until=None,
            releases=None,
            outcome=RecordOutcome((RecordHolder(1, {}),)),
            current=True,
        )
        await replace_release_timelines(session, BuildKind.DOOR, [held, replace(held, category=narrow)])
        titles = dict((await session.execute(select(TimelineTitle.category_id, TimelineTitle.id))).all())
        ids = await category_ids(session, BuildKind.DOOR, [broad, narrow])
        headlines = select(TimelineHeadline.build_id, TimelineHeadline.title_id)
        assert set((await session.execute(headlines)).all()) == {(1, titles[ids[broad]])}

        # Only the broad category is republished, yet build 1's narrow record now stands alone.
        beaten = replace(held, outcome=RecordOutcome((RecordHolder(2, {}),)))
        await replace_release_timelines(session, BuildKind.DOOR, [beaten], [broad])
        assert set((await session.execute(headlines)).all()) == {
            (1, titles[ids[narrow]]),
            (2, titles[ids[broad]]),
        }
