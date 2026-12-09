"""Publish release history through PostgreSQL and read both sides of a holder change."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from functools import partial

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from whenever import Instant

from squid.bootstrap.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.accounts.models import Account
from squid.core.builds.application.queries import BuildRecordSummary
from squid.core.events.models import DomainEvent
from squid.core.notifications.domain import NotificationMessage, SubscriptionKind
from squid.core.notifications.models import InboxNotification, NotificationProfile, NotificationSubscription
from squid.core.records.application.computation.release_history import ReleasePeriod
from squid.core.records.application.read_models import RecordListFilters
from squid.core.records.application.standings import StandingHolder, StandingOutcome
from squid.core.records.domain import BuildKind, RecordCriterion, RecordRelease
from squid.core.records.domain.categories import CategoryIdentity, DoorShape, ExtenderShape
from squid.core.records.domain.events import RecordChange, RecordChangeKind, RecordRunPublished
from squid.core.records.domain.frontier import FrontierPoint, FrontierResolution
from squid.core.records.infrastructure.queries import PostgresRecordQueries
from squid.core.records.infrastructure.reads import (
    build_title_counts,
    build_titles,
    release_outcome_at,
    release_runs,
    title_standing,
)
from squid.core.records.infrastructure.release_timelines import replace_release_timelines
from squid.core.records.models import (
    ComputationRun,
    MaterializationSource,
    RecordDefinition,
    RecordVersionAlias,
    RulesRevision,
)
from squid.core.records.timeline_models import (
    TimelineOutcome,
    TimelineOutcomeBuild,
    TimelinePeriod,
    TimelinePublication,
    TimelineTitle,
)
from squid.core.versions.models import Version
from tests.support.database import TEST_WORKER
from tests.support.record_categories import stored_category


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
            outcome=StandingOutcome((StandingHolder(7, {}),)),
            current=False,
        )
        successor = replace(
            original, held_from=switch, held_until=None, outcome=StandingOutcome((StandingHolder(10, {}),))
        )
        live = replace(
            original, held_from=None, held_until=None, outcome=StandingOutcome((StandingHolder(11, {}),)), current=True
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
        filters = RecordListFilters(edition="Java", version=str(first))
        releases = await listings.list_releases()
        assert await listings.record_criteria(filters=filters) == (RecordCriterion.SMALLEST,)
        retirement = await session.begin_nested()
        await publish([])
        assert await listings.record_criteria(filters=filters) == ()
        assert all(not edition.releases for edition in await listings.list_releases())
        await retirement.rollback()
        assert await listings.list_releases() == releases
        assert await listings.record_criteria(filters=filters) == (RecordCriterion.SMALLEST,)

        additional = replace(
            live,
            criterion=RecordCriterion.FRONTIER,
            outcome=StandingOutcome(
                (StandingHolder(11, {}),), frontier=FrontierResolution((FrontierPoint(30, (2,), (11,), ()),))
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
        read = partial(title_standing, session, title_id=live_title)
        unheld = await read(version=str(middle))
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


async def test_release_publication_keeps_the_old_outcome_and_records_retirement(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with migrated_session_factory.begin() as session:
        version = Version(edition="Java", label="42.0.0", sort_order=4200000)
        rules = RulesRevision(rules_source_digest="archive", ranking_version="1", title_format_version="1")
        session.add_all((version, rules))
        await session.flush()
        start = datetime(2026, 1, 1, tzinfo=UTC)
        original = ReleasePeriod(
            category=CategoryIdentity(DoorShape("2x2", "Door")),
            criterion=RecordCriterion.SMALLEST,
            held_from=None,
            held_until=None,
            releases=((version.id, version.id + 1),),
            outcome=StandingOutcome((StandingHolder(7, {}),)),
            current=True,
        )
        corrected = replace(original, outcome=StandingOutcome((StandingHolder(10, {}),)))
        for day, rows in enumerate(([original], [original], [corrected], [])):
            run = ComputationRun(
                rules_revision_id=rules.id,
                build_kind=BuildKind.DOOR,
                input_generation=day,
                completed_at=Instant(start + timedelta(days=day)),
            )
            session.add(run)
            await session.flush()
            await replace_release_timelines(session, BuildKind.DOOR, rows, run=run)

        assert await session.scalar(select(func.count()).select_from(TimelinePublication)) == 3
        assert await session.scalar(select(func.count()).select_from(TimelineOutcome)) == 2
        title_id = await session.scalar(select(TimelineTitle.id))
        assert title_id is not None
        read = partial(title_standing, session, version=str(version.id), title_id=title_id)
        old = await read(as_published_at=start + timedelta(days=1))
        assert old is not None
        assert old.outcome == original.outcome
        assert old.published_at == start
        new = await read(as_published_at=start + timedelta(days=2))
        assert new is not None
        assert new.outcome == corrected.outcome
        assert await read(as_published_at=start + timedelta(days=3)) is None
        retired = await read()
        assert retired is not None
        assert retired.retired_at == start + timedelta(days=3)
        assert retired.previous_publication_at == new.published_at
        assert retired.holder_build_ids == ()


async def test_all_time_standing_shares_the_title_without_covering_releases(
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
            outcome=StandingOutcome((StandingHolder(7, {}),)),
            current=True,
        )
        all_time = replace(release, releases=None, outcome=StandingOutcome((StandingHolder(8, {}),)))
        publish = partial(replace_release_timelines, session, BuildKind.DOOR)
        await publish([replace(release, outcome=StandingOutcome((StandingHolder(9, {}),)))])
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
        standing = await title_standing(session, title_id=title_id, version="all_time")
        assert standing is not None
        assert (standing.version_id, standing.holder_build_ids) == (None, (8,))
        indexed = await session.execute(select(TimelineOutcomeBuild.build_id, TimelineOutcomeBuild.tied))
        assert set(indexed) == {(7, False), (8, False)}
        with pytest.raises(IntegrityError, match="record_timeline_current_all_time_key"):
            async with session.begin_nested():
                await publish([release, all_time, replace(all_time, outcome=StandingOutcome())])


async def test_build_titles_list_each_title_once_with_its_scopes(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with migrated_session_factory.begin() as session:
        versions = [Version(edition="Java", label=f"42.0.{i}", sort_order=420000 + i) for i in range(4)]
        rules = RulesRevision(rules_source_digest="build", ranking_version="1", title_format_version="1")
        session.add_all((*versions, rules))
        await session.flush()
        ids = [version.id for version in versions]
        await session.merge(RecordVersionAlias(edition="Java", name="up_to_date", version_id=ids[3]))
        session.add(RecordVersionAlias(edition="Java", name="java-server", version_id=ids[2]))
        start = datetime(2026, 1, 1, tzinfo=UTC)
        current = ReleasePeriod(
            category=CategoryIdentity(DoorShape("2x2", "Door")),
            criterion=RecordCriterion.SMALLEST,
            held_from=None,
            held_until=None,
            releases=((ids[0], ids[2]), (ids[3], ids[3] + 1)),
            outcome=StandingOutcome((StandingHolder(7, {}),)),
            current=True,
        )
        record = TimelineTitle(
            build_kind=BuildKind.DOOR,
            edition="Java",
            base_title=current.criterion,
            category_id=await stored_category(session, current.category),
            fingerprint=b"",
        )
        session.add(record)
        await session.flush()
        session.add(
            RecordDefinition(
                record_id=record.id,
                rules_revision_id=rules.id,
                first_line="Smallest door",
                inline_name="Smallest door",
                materialization_source=MaterializationSource.EAGER,
            )
        )
        all_time = replace(current, releases=None)
        await replace_release_timelines(
            session,
            BuildKind.DOOR,
            [
                current,
                replace(
                    current,
                    releases=((ids[2], ids[3]),),
                    outcome=StandingOutcome((StandingHolder(9, {}),), ties=(7,)),
                ),
                all_time,
                replace(
                    all_time,
                    held_from=start - timedelta(days=1),
                    held_until=start,
                    outcome=StandingOutcome((StandingHolder(5, {}),)),
                    current=False,
                ),
                replace(all_time, held_from=start, current=False),
            ],
        )

        builds = await build_titles(session, [5, 7, 9])
        counts = await build_title_counts(session, [5, 7, 9])

    assert counts == {
        build: BuildRecordSummary(len(titles.held), len(titles.former)) for build, titles in builds.items()
    }
    (held,) = builds[7].held
    assert held.catalogue_name.inline == "Smallest door"
    assert (held.all_time, held.aliases, held.since) == (True, ("up_to_date",), start)
    assert [(r.first.number, r.last.number, r.through_newest) for r in held.releases] == [
        ("42.0.0", "42.0.1", False),
        ("42.0.3", "42.0.3", True),
    ]
    (tied,) = builds[7].tied
    assert (tied.all_time, tied.aliases, [r.first.number for r in tied.releases]) == (
        False,
        ("java-server",),
        ["42.0.2"],
    )
    # Links open all-time where the build holds the title there, else its newest release.
    assert held.release is None
    assert builds[9].held[0].since is None
    assert builds[9].held[0].release == RecordRelease(ids[2], 42, 0, 2)
    (former,) = builds[5].former
    assert (former.all_time, former.releases, former.since, former.until) == (
        False,
        (),
        start - timedelta(days=1),
        start,
    )
    assert builds[5].held == ()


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
            outcome=StandingOutcome((StandingHolder(7, {}),)),
            current=True,
        )
        publish = partial(replace_release_timelines, session, BuildKind.DOOR, run=run)
        (appeared, at_releases) = await publish([held, replace(held, releases=((v1, v2 + 1),))])
        title_id = appeared.record_id
        assert (appeared.kind, appeared.releases, appeared.holder_ids) == (RecordChangeKind.APPEARED, None, (7,))
        assert (at_releases.kind, at_releases.releases) == (RecordChangeKind.APPEARED, (v1, v2))

        # The new release v3 starts out held by 9 like v2, so both report one change from 7.
        taken = replace(held, outcome=StandingOutcome((StandingHolder(9, {}),)))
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


async def test_record_follows_hear_only_their_scope(migrated_session_factory: async_sessionmaker[AsyncSession]) -> None:
    sessions = migrated_session_factory
    async with sessions.begin() as session:
        older, newer = (Version(edition="Java", label=f"44.0.{i}", sort_order=440000 + i) for i in range(2))
        rules = RulesRevision(rules_source_digest="follow", ranking_version="1", title_format_version="1")
        accounts = [Account() for _ in range(4)]
        session.add_all((older, newer, rules, *accounts))
        await session.flush()
        await session.merge(RecordVersionAlias(edition="Java", name="up_to_date", version_id=newer.id))
        record = TimelineTitle(
            build_kind=BuildKind.DOOR,
            edition="Java",
            base_title=RecordCriterion.SMALLEST,
            category_id=await stored_category(session, CategoryIdentity(DoorShape("4x4", "Door"))),
            fingerprint=b"",
        )
        session.add(record)
        await session.flush()
        session.add(
            RecordDefinition(
                record_id=record.id,
                rules_revision_id=rules.id,
                first_line="Smallest 4x4 door",
                inline_name="Smallest 4x4 door",
                materialization_source=MaterializationSource.EAGER,
            )
        )
        period = ReleasePeriod(
            category=CategoryIdentity(DoorShape("4x4", "Door")),
            criterion=RecordCriterion.SMALLEST,
            held_from=None,
            held_until=None,
            releases=None,
            outcome=StandingOutcome((StandingHolder(7, {}),)),
            current=True,
        )
        await replace_release_timelines(
            session, BuildKind.DOOR, [period, replace(period, releases=((older.id, newer.id + 1),))]
        )
        taken = replace(period, outcome=StandingOutcome((StandingHolder(9, {}),)))
        # Build 9 takes the newest release only.
        changes = await replace_release_timelines(
            session,
            BuildKind.DOOR,
            [
                period,
                replace(period, releases=((older.id, older.id + 1),)),
                replace(taken, releases=((newer.id, newer.id + 1),)),
            ],
        )
        scopes = ("all_time", "up_to_date", str(newer.id), str(older.id))
        session.add_all(
            [NotificationProfile(account_id=account.id, web_enabled=True) for account in accounts]
            + [
                NotificationSubscription(
                    account_id=account.id, kind=SubscriptionKind.RECORD, record_id=record.id, record_scope=scope
                )
                for account, scope in zip(accounts, scopes, strict=True)
            ]
        )
        published = RecordRunPublished(1, BuildKind.DOOR.value, changes)
        event = DomainEvent(
            event_type=published.event_type,
            schema_version=published.schema_version,
            aggregate_kind=published.aggregate_kind,
            aggregate_id=published.aggregate_id,
            payload=published.payload(),
        )
        session.add(event)
    async with SqlAlchemyUnitOfWork(sessions, TEST_WORKER) as uow:
        await uow.notifications.materialize(event)
        await uow.commit()
    async with sessions() as session:
        notified = (await session.scalars(select(InboxNotification))).all()
    assert {notice.account_id for notice in notified} == {accounts[1].id, accounts[2].id}
    message = NotificationMessage.from_payload(notified[0].kind, notified[0].payload)
    (announced,) = message.records
    assert announced.href.endswith(f"/{record.id}?version={newer.id}")


async def test_release_runs_merge_releases_that_differ_only_by_ties(
    migrated_session_factory: async_sessionmaker[AsyncSession],
):
    async with migrated_session_factory.begin() as session:
        versions = [Version(edition="Java", label=f"43.0.{i}", sort_order=430000 + i) for i in range(3)]
        session.add_all(versions)
        await session.flush()
        first, middle, last = (version.id for version in versions)
        tied = ReleasePeriod(
            category=CategoryIdentity(DoorShape("2x3", "Trapdoor")),
            criterion=RecordCriterion.SMALLEST,
            held_from=None,
            held_until=None,
            releases=((first, first + 1),),
            outcome=StandingOutcome((StandingHolder(11, {}),), ties=(12,)),
            current=True,
        )
        alone = replace(tied, releases=((middle, last + 1),), outcome=StandingOutcome((StandingHolder(11, {}),)))
        await replace_release_timelines(session, BuildKind.DOOR, [tied, alone])
        title_id = await session.scalar(select(TimelineTitle.id))
        assert title_id is not None
        runs = await release_runs(session, title_id)
        assert [[release.version_id for release in run.releases] for run in runs] == [[last, middle, first]]
        assert str(runs[0].span) == "Java 43.0.0+"
