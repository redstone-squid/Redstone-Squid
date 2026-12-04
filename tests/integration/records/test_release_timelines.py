"""Publish release history through PostgreSQL and read both sides of a holder change."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from functools import partial

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from whenever import Instant

from squid.core.builds.domain import DoorOpeningFilter
from squid.core.pagination import FIRST_PAGE, PageSelector
from squid.core.records.application.computation.release_history import ReleasePeriod
from squid.core.records.application.models import StandingHolder, StandingOutcome
from squid.core.records.domain import BuildKind, RecordCriterion
from squid.core.records.domain.frontier import FrontierPoint, FrontierResolution
from squid.core.records.infrastructure.release_timelines import (
    build_titles,
    list_release_standings,
    release_outcome_at,
    release_runs,
    replace_release_timelines,
    title_standing,
)
from squid.core.records.models import (
    ComputationRun,
    MaterializationSource,
    Record,
    RecordDefinition,
    RecordLedgerEntry,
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
            category_key="door:door|2x3|t[]|Trapdoor:r[]:p[]",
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
            kind=BuildKind.DOOR,
            category_key=original.category_key,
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
        additional = replace(
            live,
            criterion=RecordCriterion.FRONTIER,
            outcome=StandingOutcome(
                (StandingHolder(11, {}),), frontier=FrontierResolution((FrontierPoint(30, (2,), (11,), ()),))
            ),
        )
        await publish([original, successor, live, additional])
        first_page = await list_page(selector=FIRST_PAGE, criterion=None)
        assert first_page.total == 2
        assert first_page.next is not None
        second_page = await list_page(selector=PageSelector(cursor=first_page.next.cursor), criterion=None)
        assert first_page.items[0].title_id != second_page.items[0].title_id
        (frontier,) = (
            standing.outcome.frontier
            for standing in (*first_page.items, *second_page.items)
            if standing.outcome.frontier
        )
        assert frontier.points[0].holder_ids == (11,)
        smallest = await list_page(selector=FIRST_PAGE, criterion=RecordCriterion.SMALLEST)
        assert smallest.total == 1
        flipped = await list_page(selector=FIRST_PAGE, criterion=None, opening=DoorOpeningFilter.parse("3x2"))
        assert flipped.total == 2
        excluded = await list_page(selector=FIRST_PAGE, criterion=None, opening=DoorOpeningFilter.parse("3x3"))
        assert excluded.total == 0
        shared = smallest.items[0]
        assert shared.outcome == live.outcome
        runs = await release_runs(session, shared.title_id)
        assert [([r.version_id for r in run.releases], run.holder_build_ids) for run in runs] == [
            ([last], (11,)),
            ([first], (11,)),
        ]
        read = partial(title_standing, session, title_id=shared.title_id)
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


async def test_release_publication_keeps_the_old_outcome_and_records_retirement(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with migrated_session_factory.begin() as session:
        version = Version(edition="Java", major_version=42, minor_version=0, patch_number=0)
        rules = RulesRevision(rules_source_digest="archive", ranking_version="1", title_format_version="1")
        session.add_all((version, rules))
        await session.flush()
        start = datetime(2026, 1, 1, tzinfo=UTC)
        original = ReleasePeriod(
            edition="Java",
            category_key="door:door|2x2|t[]|Door:r[]:p[]",
            criterion=RecordCriterion.SMALLEST,
            held_from=None,
            held_until=None,
            releases=((version.id, version.id + 1),),
            outcome=StandingOutcome((StandingHolder(7, {}),)),
            current=True,
        )
        corrected = replace(original, outcome=StandingOutcome((StandingHolder(10, {}),)))
        legacy_record = Record(
            build_kind=BuildKind.DOOR,
            criterion=original.criterion,
            version_id=version.id,
            category_key=original.category_key,
        )
        legacy_at = Instant(start - timedelta(days=1))
        legacy_run = ComputationRun(
            rules_revision_id=rules.id, build_kind=BuildKind.DOOR, input_generation=0, completed_at=legacy_at
        )
        session.add_all((legacy_record, legacy_run))
        await session.flush()
        definition = RecordDefinition(
            record_id=legacy_record.id,
            rules_revision_id=rules.id,
            first_line="Published title",
            inline_name="Published title",
            materialization_source=MaterializationSource.EAGER,
        )
        session.add(definition)
        await session.flush()
        session.add(
            RecordLedgerEntry(
                record_id=legacy_record.id,
                run_id=legacy_run.id,
                definition_id=definition.id,
                published_at=legacy_at,
                retired=False,
                holders=[{"build_id": 6, "metric_snapshot": {"volume": 30}}],
            )
        )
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
        legacy = await read(as_published_at=legacy_at.to_stdlib())
        assert legacy is not None
        assert legacy.catalogue_name is not None
        assert legacy.catalogue_name.inline == "Published title"
        assert legacy.holder_build_ids == (6,)
        assert legacy.metrics["volume"].value == 30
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
        version = Version(edition="Java", major_version=42, minor_version=0, patch_number=0)
        session.add(version)
        await session.flush()
        release = ReleasePeriod(
            edition="Java",
            category_key="door:door|2x2|t[]|Door:r[]:p[]",
            criterion=RecordCriterion.SMALLEST,
            held_from=None,
            held_until=None,
            releases=((version.id, version.id + 1),),
            outcome=StandingOutcome((StandingHolder(7, {}),)),
            current=True,
        )
        all_time = replace(release, releases=None, outcome=StandingOutcome((StandingHolder(8, {}),)))
        publish = partial(replace_release_timelines, session, BuildKind.DOOR)
        await publish([release, all_time])
        assert await session.scalar(select(func.count()).select_from(TimelineTitle)) == 1
        outcome = await release_outcome_at(
            session,
            kind=BuildKind.DOOR,
            category_key=release.category_key,
            criterion=release.criterion,
            version_id=version.id,
        )
        assert outcome == release.outcome
        title_id = await session.scalar(select(TimelineTitle.id))
        assert title_id is not None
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
        versions = [Version(edition="Java", major_version=42, minor_version=0, patch_number=i) for i in range(4)]
        rules = RulesRevision(rules_source_digest="build", ranking_version="1", title_format_version="1")
        session.add_all((*versions, rules))
        await session.flush()
        ids = [version.id for version in versions]
        await session.merge(RecordVersionAlias(edition="Java", name="up_to_date", version_id=ids[3]))
        session.add(RecordVersionAlias(edition="Java", name="java-server", version_id=ids[2]))
        start = datetime(2026, 1, 1, tzinfo=UTC)
        current = ReleasePeriod(
            edition="Java",
            category_key="door:door|2x2|t[]|Door:r[]:p[]",
            criterion=RecordCriterion.SMALLEST,
            held_from=None,
            held_until=None,
            releases=((ids[0], ids[2]), (ids[3], ids[3] + 1)),
            outcome=StandingOutcome((StandingHolder(7, {}),)),
            current=True,
        )
        record = Record(
            build_kind=BuildKind.DOOR, criterion=current.criterion, version_id=None, category_key=current.category_key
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
    assert builds[9].held[0].since is None
    (former,) = builds[5].former
    assert (former.all_time, former.releases, former.since, former.until) == (
        False,
        (),
        start - timedelta(days=1),
        start,
    )
    assert builds[5].held == ()
