"""Record queries that other packages may use.

Other packages join their own SQL against record titles and outcomes. They import
those tables and the shared title queries from this module only; the rest of
`squid.core.records` storage is private to records.
"""

from collections import defaultdict
from collections.abc import Collection, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Literal
from typing import cast as type_cast

from sqlalchemy import (
    ColumnElement,
    DateTime,
    Integer,
    Nullable,
    Select,
    and_,
    cast,
    exists,
    false,
    func,
    literal,
    null,
    or_,
    select,
)
from sqlalchemy.dialects.postgresql import Range
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased, joinedload
from sqlalchemy.sql.elements import SQLColumnExpression
from whenever import Instant

from squid.core.builds.domain import BuildStatus
from squid.core.builds.models import Build
from squid.core.catalogue.domain.titles import CatalogueName
from squid.core.errors import DataIntegrityError
from squid.core.records.application.doors.multi_size_records import MultiSizeWins
from squid.core.records.application.metrics import RecordMetric
from squid.core.records.application.read_models import RecordCriterionTab, ReleaseRun
from squid.core.records.application.results import RecordHolderPeriod, RecordInScope, RecordResult
from squid.core.records.domain import RecordCriterion, RecordVersionShortcut
from squid.core.records.domain.categories import CategoryIdentity
from squid.core.records.domain.holdings import BuildHoldings, Holding
from squid.core.records.domain.models import RELEASE_KEY, RecordRelease
from squid.core.records.infrastructure.categories import category_ids
from squid.core.records.models import (
    MultiSizeRecordHolder,
    RecordDefinition,
    RecordRecomputeQueueItem,
    RecordVersionAlias,
)
from squid.core.records.timeline_models import (
    RecordCategory,
    TimelineCurrent,
    TimelineHeadline,
    TimelineOutcome,
    TimelineOutcomeBuild,
    TimelinePeriod,
    TimelinePublication,
    TimelinePublishedOutcome,
    TimelineTitle,
    in_scope,
)
from squid.core.versions.domain import Edition, ReleaseRange
from squid.core.versions.infrastructure.catalogue import ReleaseSnapshot
from squid.core.versions.models import Version

__all__ = [
    "RecordCategory",
    "RecordDefinition",
    "RecordVersionAlias",
    "TimelineCurrent",
    "TimelineOutcomeBuild",
    "TimelineTitle",
    "criterion_tabs",
    "current_rows",
    "describe_results",
    "in_scope",
    "record_in_scope",
    "release_ids",
    "release_outcome_at",
    "release_runs",
    "title_criteria",
    "title_definitions",
]


async def release_outcome_at(
    session: AsyncSession,
    *,
    category: CategoryIdentity,
    criterion: RecordCriterion,
    version_id: int,
    at: datetime | None = None,
) -> RecordResult | None:
    """Return a release's current outcome, or its reconstructed outcome at a UTC instant."""
    ids = await category_ids(session, category.kind, [category], create=False)
    if category not in ids:
        return None
    query = _release_rows(version_id, at).where(
        TimelineTitle.category_id == ids[category], TimelineTitle.base_title == criterion
    )
    row = (await session.execute(query)).one_or_none()
    return RecordResult.from_payload(row.payload) if row is not None else None


async def record_in_scope(
    session: AsyncSession,
    *,
    title_id: int,
    version: str,
    at: datetime | None = None,
    as_published_at: datetime | None = None,
) -> RecordInScope | None:
    """Return a title's result in a scope, with its holder history when read as current.

    `version` is `all_time`, a release number, a version ID or an alias name of the title's edition. A
    current result without holders keeps its history and, once archived, when it
    retired. Return None for an unknown title or scope, or when nothing was held at
    `at` or published by `as_published_at`.
    """
    title = await session.get(TimelineTitle, title_id, options=[joinedload(TimelineTitle.category)])
    if title is None:
        return None
    release = await _resolve_scope(session, type_cast(Edition, title.edition), version)
    if release is False:
        return None
    version_id = release.id if release is not None else None
    if as_published_at is not None:
        published = await _published_result(session, title, release, as_published_at)
        return await _name(session, published) if published is not None else None
    model = TimelineCurrent if at is None else TimelinePeriod
    query = (
        select(TimelineOutcome.payload)
        .join(model, model.outcome_id == TimelineOutcome.id)
        .where(model.title_id == title_id, in_scope(model, version_id))
    )
    if at is not None:
        if at.utcoffset() is None:
            msg = "A record history lookup needs a timezone-aware instant."
            raise ValueError(msg)
        if release is not None and release.released_at is not None and release.released_at.to_stdlib() > at:
            return None
        query = query.where(TimelinePeriod.held_during.contains(literal(at, type_=DateTime(timezone=True))))
    payload = await session.scalar(query)
    if payload is None and at is not None:
        return None
    result = _in_scope(title, RecordResult.from_payload(payload) if payload else RecordResult(), release)
    if at is not None:
        return await _name(session, result)
    changed_at = await session.scalar(
        select(func.max(TimelinePublication.published_at)).where(TimelinePublication.title_id == title_id)
    )
    result = replace(
        result,
        history=await _history(session, title, release),
        changed_at=changed_at.to_stdlib() if changed_at is not None else None,
    )
    if payload is None:
        result = await _retirement(session, result)
    return await _name(session, result)


async def _resolve_scope(session: AsyncSession, edition: Edition, version: str) -> Version | Literal[False] | None:
    """Return the release a scope key names, None for all-time, or False when it names none."""
    if version == RecordVersionShortcut.ALL_TIME:
        return None
    if RELEASE_KEY.fullmatch(version):
        release = await session.get(Version, int(version))
    elif "." in version:
        release = await session.scalar(select(Version).where(Version.numbered(version, edition)))
    else:
        release = await session.scalar(
            select(Version)
            .join(RecordVersionAlias, RecordVersionAlias.version_id == Version.id)
            .where(RecordVersionAlias.edition == edition, RecordVersionAlias.name == version)
        )
    return release if release is not None and release.edition == edition else False


async def _history(
    session: AsyncSession, title: TimelineTitle, release: Version | None
) -> tuple[RecordHolderPeriod, ...]:
    """Return the scope's holder periods in order, merging neighbours with the same holders and metrics.

    A release's history starts when it was released, since nothing held it earlier.
    """
    period = TimelinePeriod
    lower = func.lower(period.held_during, type_=DateTime(timezone=True))
    held_from = (
        lower
        if release is None or release.released_at is None
        else func.greatest(lower, literal(release.released_at.to_stdlib(), type_=DateTime(timezone=True)))
    )
    held_until = func.upper(period.held_during, type_=DateTime(timezone=True))
    rows = await session.execute(
        select(held_from, held_until, TimelineOutcome.payload)
        .select_from(period)
        .join(TimelineOutcome, TimelineOutcome.id == period.outcome_id)
        .where(
            period.title_id == title.id,
            in_scope(period, release.id if release is not None else None),
            or_(held_until.is_(None), held_until > held_from),
        )
        .order_by(held_from)
    )
    history: list[RecordHolderPeriod] = []
    for since, until, payload in rows:
        old = _in_scope(title, RecordResult.from_payload(payload), release)
        if (
            history
            and history[-1].held_until == since
            and (history[-1].build_ids, history[-1].metrics)
            == (
                old.holder_build_ids,
                old.metrics,
            )
        ):
            history[-1] = replace(history[-1], held_until=until)
        elif old.holder_build_ids:
            history.append(RecordHolderPeriod(old.holder_build_ids, since, until, old.metrics))
    return tuple(history)


async def _retirement(session: AsyncSession, result: RecordInScope) -> RecordInScope:
    """Add when the scope lost its holders, from the first publication after the last one that had any."""
    previous = (
        select(TimelinePublication.id, TimelinePublication.published_at)
        .join(TimelinePublishedOutcome, TimelinePublishedOutcome.publication_id == TimelinePublication.id)
        .where(
            TimelinePublication.title_id == result.title_id,
            in_scope(TimelinePublishedOutcome, result.version_id),
        )
        .order_by(TimelinePublication.id.desc())
        .limit(1)
        .subquery()
    )
    row = (
        await session.execute(
            select(TimelinePublication.published_at, previous.c.published_at)
            .join(previous, TimelinePublication.id > previous.c.id)
            .where(TimelinePublication.title_id == result.title_id)
            .order_by(TimelinePublication.id)
            .limit(1)
        )
    ).one_or_none()
    if row is None:
        return result
    retired_at, last_seen_at = row
    return replace(result, retired_at=retired_at.to_stdlib(), previous_publication_at=last_seen_at.to_stdlib())


async def _published_result(
    session: AsyncSession, title: TimelineTitle, release: Version | None, at: datetime
) -> RecordInScope | None:
    version_id = release.id if release is not None else None
    publication_id = await session.scalar(
        select(TimelinePublication.id)
        .where(TimelinePublication.title_id == title.id, TimelinePublication.published_at <= Instant(at))
        .order_by(TimelinePublication.published_at.desc(), TimelinePublication.id.desc())
        .limit(1)
    )
    if publication_id is None:
        return None
    row = (
        await session.execute(
            select(TimelineOutcome.payload, TimelinePublication.published_at, TimelinePublication.run_id)
            .select_from(TimelinePublication)
            .join(TimelinePublishedOutcome, TimelinePublishedOutcome.publication_id == TimelinePublication.id)
            .join(TimelineOutcome, TimelineOutcome.id == TimelinePublishedOutcome.outcome_id)
            .where(TimelinePublication.id == publication_id, in_scope(TimelinePublishedOutcome, version_id))
        )
    ).one_or_none()
    if row is None:
        return None
    payload, published_at, run_id = row
    return replace(
        _in_scope(title, RecordResult.from_payload(payload), release),
        published_at=published_at.to_stdlib(),
        publication_baseline=run_id is None,
    )


async def _name(session: AsyncSession, result: RecordInScope) -> RecordInScope:
    if result.catalogue_name is not None:
        return result
    (result,) = await _name_results(session, (result,))
    return result


type ReleaseRunHolding = tuple[tuple[int, ...], Mapping[str, RecordMetric]]


async def release_runs(session: AsyncSession, title_id: int) -> tuple[ReleaseRun, ...]:
    """Return a title's runs of releases with the same holders and measurements, newest first.

    Ties and contenders' missing facts may differ inside a run. Holders are left for the
    caller to describe.
    """
    title = await session.get(TimelineTitle, title_id, options=[joinedload(TimelineTitle.category)])
    if title is None:
        return ()
    rows = await session.execute(
        select(Version, Nullable(TimelineCurrent.outcome_id), TimelineOutcome.payload)
        .outerjoin(
            TimelineCurrent,
            and_(
                TimelineCurrent.title_id == title_id,
                TimelineCurrent.releases.contains(cast(Version.id, Integer)),
            ),
        )
        .outerjoin(TimelineOutcome, TimelineOutcome.id == TimelineCurrent.outcome_id)
        .where(Version.edition == title.edition)
        .order_by(Version.sort_order.desc())
    )
    # Each run is its releases, newest first, and the holders and measurements they share.
    runs: list[tuple[list[Version], ReleaseRunHolding]] = []
    outcomes: dict[int, ReleaseRunHolding] = {}
    newest_id: int | None = None
    continues = False
    for release, outcome_id, payload in rows:
        newest_id = newest_id or release.id
        if outcome_id is None:
            continues = False
            continue
        if outcome_id not in outcomes:
            result = _in_scope(title, RecordResult.from_payload(payload), release)
            outcomes[outcome_id] = result.holder_build_ids, result.metrics
        if continues and outcomes[outcome_id] == runs[-1][1]:
            runs[-1][0].append(release)
        else:
            runs.append(([release], outcomes[outcome_id]))
        continues = True
    return tuple(
        ReleaseRun(
            tuple(RecordRelease.from_version(release.id, release.release) for release in releases),
            ReleaseRange(releases[-1].release, releases[0].release, releases[0].id == newest_id),
            *holding,
        )
        for releases, holding in runs
    )


async def title_criteria(session: AsyncSession, title_id: int) -> tuple[RecordCriterionTab, ...]:
    """Return every title of the title's category, including itself, in criterion order."""
    title = aliased(TimelineTitle)
    titles = await session.scalars(
        select(TimelineTitle.id).join(title, title.category_id == TimelineTitle.category_id).where(title.id == title_id)
    )
    return await criterion_tabs(session, titles.all())


async def criterion_tabs(session: AsyncSession, title_ids: Collection[int]) -> tuple[RecordCriterionTab, ...]:
    """Return the named titles among `title_ids`, in criterion order."""
    definitions = await title_definitions(session, title_ids)
    names = _names(definitions)
    order = list(RecordCriterion)
    return tuple(
        sorted(
            (
                RecordCriterionTab(each.id, RecordCriterion(each.base_title), name)
                for each, _ in definitions.values()
                if (name := names.get(each.id)) is not None
            ),
            key=lambda tab: order.index(tab.criterion),
        )
    )


async def _name_results(session: AsyncSession, results: tuple[RecordInScope, ...]) -> tuple[RecordInScope, ...]:
    names = _names(await title_definitions(session, [result.title_id for result in results]))
    return tuple(
        replace(result, catalogue_name=name) if (name := names.get(result.title_id)) is not None else result
        for result in results
    )


def _names(titles: Mapping[int, tuple[TimelineTitle, RecordDefinition]]) -> dict[int, CatalogueName]:
    return {
        title.id: definition.name_for_category(title.category.identity, title.base_title)
        for title, definition in titles.values()
    }


async def title_definitions(
    session: AsyncSession, title_ids: Collection[int], *, require_all: bool = False
) -> dict[int, tuple[TimelineTitle, RecordDefinition]]:
    """Return each title with its latest wording."""
    if not title_ids:
        return {}
    rows = await session.execute(
        select(TimelineTitle, RecordDefinition)
        .join(RecordDefinition, RecordDefinition.id == RecordDefinition.latest_id(TimelineTitle.id))
        .where(TimelineTitle.id.in_(title_ids))
        .options(joinedload(TimelineTitle.category))
    )
    definitions = {title.id: (title, definition) for title, definition in rows}
    if require_all and (unnamed := sorted(set(title_ids) - definitions.keys())):
        msg = "A record title has no name."
        raise DataIntegrityError(msg, context={"record_ids": unnamed})
    return definitions


@dataclass(slots=True)
class _Result:
    """Where one build has one result on a title now, and when it held the title."""

    all_time: bool = False
    releases: set[int] = field(default_factory=set)
    # (held_from, held_until, all-time) of each reconstructed period the build held.
    periods: list[tuple[datetime, datetime | None, bool]] = field(default_factory=list)

    def dates(self, *, current: bool) -> tuple[datetime | None, datetime | None]:
        """When the build's current holding began, or its former holding's span.

        All-time periods are preferred when the build held the title there.
        """
        periods = [p for p in self.periods if not current or p[1] is None]
        periods = [p for p in periods if p[2]] or periods
        if not periods:
            return None, None
        if current:
            return min(start for start, _, _ in periods), None
        ends = [end for _, end, _ in periods if end is not None]
        return min(start for start, _, _ in periods), max(ends) if ends else None


async def _results(
    session: AsyncSession, build_ids: Collection[int], *, headlines_only: bool = False
) -> dict[tuple[int, int, bool], _Result]:
    """Map (build, title, tied) to where and when the build stands on the title.

    `headlines_only` leaves out ties and the titles held now that aren't headlines, which are most.
    """
    held: dict[tuple[int, int, bool], _Result] = defaultdict(_Result)
    builds = TimelineOutcomeBuild
    no_period = null().cast(TimelinePeriod.held_during.type)
    current = (
        select(builds.build_id, builds.tied, TimelineCurrent.title_id, TimelineCurrent.releases, no_period)
        .join(TimelineCurrent, TimelineCurrent.outcome_id == builds.outcome_id)
        .where(builds.build_id.in_(build_ids))
    )
    past = (
        select(
            builds.build_id, builds.tied, TimelinePeriod.title_id, TimelinePeriod.releases, TimelinePeriod.held_during
        )
        .join(TimelinePeriod, TimelinePeriod.outcome_id == builds.outcome_id)
        .where(builds.build_id.in_(build_ids), ~builds.tied)
    )
    if headlines_only:

        def is_headline(build_id: SQLColumnExpression[int], title_id: SQLColumnExpression[int]) -> ColumnElement[bool]:
            return exists().where(TimelineHeadline.build_id == build_id, TimelineHeadline.title_id == title_id)

        held_now = current.where(~builds.tied).cte("held_now")
        # Materialized, or PostgreSQL applies the filter below to every period of every build.
        history = past.cte("history").prefix_with("MATERIALIZED")
        former = ~exists().where(held_now.c.build_id == history.c.build_id, held_now.c.title_id == history.c.title_id)
        current = current.where(~builds.tied, is_headline(builds.build_id, TimelineCurrent.title_id))
        past = select(history).where(former | is_headline(history.c.build_id, history.c.title_id))
    for build_id, tied, title_id, releases, during in await session.execute(current.union_all(past)):
        result = held[build_id, title_id, tied]
        if during is not None:
            assert during.lower is not None
            result.periods.append((during.lower, during.upper, releases is None))
        elif releases is None:
            result.all_time = True
        else:
            result.releases.update(release_ids(releases))
    return held


def record_holders(build_ids: Collection[int] | None = None) -> Select[int]:
    """Select the approved builds, of `build_ids` if given, that hold a record now, each once.

    That is a named title, or some sizes of a record that covers many.
    """
    named = select(RecordDefinition.record_id).where(RecordDefinition.record_id == TimelineCurrent.title_id)
    titles = (
        select(TimelineOutcomeBuild.build_id)
        .join(TimelineCurrent, TimelineCurrent.outcome_id == TimelineOutcomeBuild.outcome_id)
        .join(Build, Build.id == TimelineOutcomeBuild.build_id)
        .where(~TimelineOutcomeBuild.tied, Build.submission_status == BuildStatus.APPROVED, named.exists())
    )
    spans = (
        select(MultiSizeRecordHolder.build_id)
        .join(Build, Build.id == MultiSizeRecordHolder.build_id)
        .where(Build.submission_status == BuildStatus.APPROVED)
    )
    if build_ids is not None:
        titles = titles.where(TimelineOutcomeBuild.build_id.in_(build_ids))
        spans = spans.where(MultiSizeRecordHolder.build_id.in_(build_ids))
    return select(titles.union(spans).subquery().c.build_id)


async def build_holdings(
    session: AsyncSession,
    build_ids: Collection[int],
    *,
    headlines_only: bool = False,
    won: Mapping[int, MultiSizeWins] | None = None,
) -> dict[int, BuildHoldings]:
    """Return the titles each build holds, ties or held, each once with its scopes.

    A build holds a title where a current outcome lists it as a holder, and held it
    where a reconstructed period did. A title held before but in no scope now is former.
    With `headlines_only`, only headline titles are returned, so no ties; a build can
    hold thousands of titles that a broader one implies, and naming them is most of the cost.
    A title that the ranges `won` already cover isn't a headline.
    """
    if not build_ids:
        return {}
    held = await _results(session, build_ids, headlines_only=headlines_only)
    headlines = select(TimelineHeadline.build_id, TimelineHeadline.title_id).where(
        TimelineHeadline.build_id.in_(build_ids)
    )
    headline_keys = {(build_id, title_id) for build_id, title_id in await session.execute(headlines)}
    if not held:
        return {}
    titles = await title_definitions(session, {title_id for _, title_id, _ in held})

    group_of: dict[tuple[int, int, bool], str] = {}
    standings: dict[int, list[tuple[str, CategoryIdentity]]] = defaultdict(list)
    for (build_id, title_id, tied), result in held.items():
        if (definition := titles.get(title_id)) is None:
            continue
        title = definition[0]
        group = "tied" if tied else "held" if result.all_time or result.releases else "former"
        group_of[build_id, title_id, tied] = group
        if group != "tied":
            standings[build_id].append((title.base_title, title.category.identity))

    def is_headline(build_id: int, title_id: int, group: str) -> bool:
        # Only held titles have stored headlines. A former title is one unless a broader title
        # the build holds or held implies it. Comparing it with held headlines is enough, as one
        # of them is broader than any other title held.
        if group != "former":
            if (build_id, title_id) not in headline_keys:
                return False
            title, result = titles[title_id][0], held[build_id, title_id, group == "tied"]
            return (
                (ranges := (won or {}).get(build_id)) is None
                or title.base_title != RecordCriterion.SMALLEST
                or not ranges.covers(title.category.identity, all_time=result.all_time, releases=result.releases)
            )
        title = titles[title_id][0]
        identity = title.category.identity
        return not any(
            criterion == title.base_title and category.is_broader_than(identity)
            for criterion, category in standings[build_id]
        )

    snapshot = await ReleaseSnapshot.load(session)
    releases = snapshot.releases
    aliases: dict[int, list[str]] = defaultdict(list)
    for name, version_id in await session.execute(
        select(RecordVersionAlias.name, RecordVersionAlias.version_id)
        .where(RecordVersionAlias.version_id.is_not(None))
        .order_by(RecordVersionAlias.name != RecordVersionShortcut.UP_TO_DATE, RecordVersionAlias.name)
    ):
        aliases[type_cast(int, version_id)].append(name)

    found: dict[int, dict[str, list[Holding]]] = defaultdict(lambda: defaultdict(list))
    for (build_id, title_id, tied), group in group_of.items():
        headline = is_headline(build_id, title_id, group)
        if headlines_only and not headline:
            continue
        result = held[build_id, title_id, tied]
        title, definition = titles[title_id]
        identity = title.category.identity
        unrestricted_name, restrictions = definition.unrestricted_name(identity, title.base_title)
        since, until = (None, None) if tied else result.dates(current=group == "held")
        newest = max(
            (id_ for id_ in result.releases if id_ in releases and not result.all_time),
            key=lambda id_: releases[id_].sort_key,
            default=None,
        )
        found[build_id][group].append(
            Holding(
                title.id,
                definition.name_for_category(identity, title.base_title),
                type_cast(Edition, title.edition),
                None if newest is None else RecordRelease.from_version(newest, releases[newest]),
                criterion=RecordCriterion(title.base_title),
                unrestricted_name=unrestricted_name,
                category_name=definition.name_for_category(identity, title.base_title, omit_criterion=True),
                restrictions=restrictions,
                all_time=result.all_time,
                aliases=tuple(name for id_ in sorted(result.releases) for name in aliases.get(id_, ())),
                releases=snapshot.catalogue.ranges(str(releases[id_]) for id_ in result.releases if id_ in releases),
                since=since,
                until=until,
                retired=not title.fingerprint,
                headline=headline,
                build_id=build_id,
            )
        )

    def named(titles: list[Holding]) -> tuple[Holding, ...]:
        return tuple(sorted(titles, key=lambda title: (title.catalogue_name.inline, title.record_id)))

    return {
        build_id: BuildHoldings(held=named(groups["held"]), former=named(groups["former"]), tied=named(groups["tied"]))
        for build_id, groups in found.items()
    }


def release_ids(releases: Sequence[Range[int]]) -> Iterator[int]:
    """Yield the release IDs a stored multirange covers."""
    # PostgreSQL stores integer ranges in their canonical half-open form.
    for run in releases:
        assert run.lower is not None and run.upper is not None
        yield from range(run.lower, run.upper)


def current_rows(scope: frozenset[int] | None) -> Select[int, Version | None]:
    """Select every current outcome in a scope, with its category and the release it is read at.

    `scope` is None for all-time, otherwise the releases to read; a title is read at the
    one in its edition. Listings filter and group these rows without joining titles.
    """
    current = TimelineCurrent
    statement = (
        select(current.title_id, Version)
        .select_from(current)
        .join(RecordCategory, RecordCategory.id == current.category_id)
    )
    if scope is None:
        statement = statement.outerjoin(Version, false()).where(current.releases.is_(None))
    else:
        statement = statement.join(
            Version,
            and_(
                Version.id.in_(scope),
                Version.edition == RecordCategory.edition,
                current.releases.contains(cast(Version.id, Integer)),
            ),
        )
    return type_cast(Select[int, Version | None], statement)


async def describe_results(
    session: AsyncSession,
    rows: Sequence[tuple[int, dict[str, object], Version | None]],
    *,
    definitions: Mapping[int, tuple[TimelineTitle, RecordDefinition]] | None = None,
) -> tuple[RecordInScope, ...]:
    """Name each title ID, outcome and release, adding when it changed and when its holders began.

    Raise `DataIntegrityError` for a title without a name.
    """
    if not rows:
        return ()
    ids = {title_id for title_id, _, _ in rows}
    if definitions is None:
        definitions = await title_definitions(session, ids, require_all=True)
    names = _names(definitions)
    results = tuple(
        _in_scope(definitions[title_id][0], RecordResult.from_payload(payload), release)
        for title_id, payload, release in rows
    )
    changed = dict(
        (
            await session.execute(
                select(TimelinePublication.title_id, func.max(TimelinePublication.published_at))
                .where(TimelinePublication.title_id.in_(ids))
                .group_by(TimelinePublication.title_id)
            )
        ).all()
    )
    pending = set(await session.scalars(select(RecordRecomputeQueueItem.build_kind).distinct()))
    since = await _holders_since(session, results)
    return tuple(
        replace(
            result,
            catalogue_name=names[result.title_id],
            changed_at=at.to_stdlib() if (at := changed.get(result.title_id)) is not None else None,
            holder_since=since.get((result.title_id, result.version_id)),
            refresh_pending=result.build_kind in pending,
        )
        for result in results
    )


async def _holders_since(
    session: AsyncSession, results: Collection[RecordInScope]
) -> dict[tuple[int, int | None], datetime]:
    """When each result's holders began their open period, all-time or at its release.

    A release's period starts no earlier than the release itself. History replays only dated
    builds, so when an undated build holds a title, the open period still belongs to an
    earlier holder. Such results, and any without an open period, are left out.
    """
    period = TimelinePeriod
    version_ids = {result.version_id for result in results if result.version_id is not None}
    held_from = func.greatest(func.lower(period.held_during), Version.released_at, type_=DateTime(timezone=True))
    # The exclusion constraints leave at most one open period per title and release.
    rows = await session.execute(
        select(period.title_id, Version.id, held_from, TimelineOutcomeBuild.build_id)
        .join(
            TimelineOutcomeBuild,
            and_(TimelineOutcomeBuild.outcome_id == period.outcome_id, TimelineOutcomeBuild.tied.is_(False)),
        )
        .outerjoin(Version, and_(Version.id.in_(version_ids), period.releases.contains(cast(Version.id, Integer))))
        .where(
            period.title_id.in_({result.title_id for result in results}),
            func.upper_inf(period.held_during),
            or_(period.releases.is_(None), Version.id.is_not(None)),
        )
    )
    periods: dict[tuple[int, int | None], tuple[datetime, set[int]]] = {}
    for title_id, version_id, start, build_id in rows:
        periods.setdefault((title_id, version_id), (start, set()))[1].add(build_id)
    since: dict[tuple[int, int | None], datetime] = {}
    for result in results:
        key = (result.title_id, result.version_id)
        if key in periods and periods[key][1] == set(result.holder_build_ids):
            since[key] = periods[key][0]
    return since


def _in_scope(title: TimelineTitle, result: RecordResult, release: Version | None) -> RecordInScope:
    return RecordInScope(
        title.id,
        release.id if release is not None else None,
        title.category_id,
        title.category.identity,
        RecordCriterion(title.base_title),
        result,
        metrics=result.metrics(title.build_kind),
        release=RecordRelease.from_version(release.id, release.release) if release is not None else None,
    )


def _release_rows(version_id: int, at: datetime | None = None) -> Select[TimelineTitle, dict[str, object]]:
    model = TimelineCurrent if at is None else TimelinePeriod
    query = (
        select(TimelineTitle, TimelineOutcome.payload)
        .select_from(TimelineOutcome)
        .join(model, model.outcome_id == TimelineOutcome.id)
        .join(TimelineTitle, TimelineTitle.id == model.title_id)
        .join(Version, Version.edition == TimelineTitle.edition)
        .where(
            Version.id == version_id,
            model.releases.contains(cast(Version.id, Integer)),
        )
    )
    if at is not None:
        if at.utcoffset() is None:
            msg = "A record history lookup needs a timezone-aware instant."
            raise ValueError(msg)
        instant = literal(at, type_=DateTime(timezone=True))
        query = query.where(
            TimelinePeriod.held_during.contains(instant),
            or_(Version.released_at.is_(None), Version.released_at <= instant),
        )
    return query
