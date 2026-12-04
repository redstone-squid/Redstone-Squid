"""Publish and query release-specific outcomes and dated holder periods."""

import hashlib
import json
from collections import defaultdict
from collections.abc import Collection, Iterable, Iterator, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from itertools import batched
from re import fullmatch
from typing import Literal
from typing import cast as type_cast

from sqlalchemy import (
    DateTime,
    Integer,
    Select,
    and_,
    cast,
    delete,
    exists,
    false,
    func,
    insert,
    literal,
    literal_column,
    null,
    or_,
    select,
    tuple_,
)
from sqlalchemy.dialects.postgresql import MultiRange, Range, distinct_on
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased
from whenever import Instant

from squid.core.catalogue.domain.titles import CatalogueName
from squid.core.errors import DataIntegrityError
from squid.core.records.application.computation.progress import record_rebuild_checkpoint
from squid.core.records.application.computation.release_history import ReleasePeriod
from squid.core.records.application.metrics import holder_metrics
from squid.core.records.application.models import (
    RecordCriterionTab,
    RecordHolderPeriod,
    ReleaseRun,
    StandingHolder,
    StandingOutcome,
    TitleStanding,
)
from squid.core.records.domain import BuildKind, RecordCriterion, RecordVersionShortcut
from squid.core.records.domain.build_records import BuildRecords, BuildTitle
from squid.core.records.domain.events import FrontierGain, RecordChange, RecordChangeKind
from squid.core.records.domain.models import RecordRelease
from squid.core.records.infrastructure.frontier import FRONTIER
from squid.core.records.models import (
    ComputationRun,
    Record,
    RecordDefinition,
    RecordLedgerEntry,
    RecordRecomputeQueueItem,
    RecordVersionAlias,
)
from squid.core.records.timeline_models import (
    TimelineCurrent,
    TimelineOutcome,
    TimelineOutcomeBuild,
    TimelinePeriod,
    TimelinePublication,
    TimelinePublishedOutcome,
    TimelineTitle,
    in_scope,
)
from squid.core.versions.domain import Edition, ReleaseCatalogue
from squid.core.versions.models import Version

type _Releases = tuple[Range[int], ...] | None
"""Stored release runs, or None for all-time."""


async def replace_release_timelines(
    session: AsyncSession,
    kind: BuildKind,
    periods: Sequence[ReleasePeriod],
    keys: Collection[str] | None = None,
    *,
    skip: Collection[str] = (),
    run: ComputationRun | None = None,
    frontier_baselined: bool = True,
) -> tuple[RecordChange, ...]:
    """Replace the titles of the category `keys`, or every title of the kind when None.

    A title among them without periods retires. Categories in `skip`, which a newer
    batch has published, are left as they are. Changed standings are archived for
    the accepted `run`. Return how each changed title's current standing changed, by
    scope; frontier gains are left out until the kind's frontier is baselined.
    """
    titles = await session.scalars(select(TimelineTitle).where(TimelineTitle.build_kind == kind))
    existing = {
        (title.edition, title.category_key, title.base_title): title
        for title in titles
        if (keys is None or title.category_key in keys) and title.category_key not in skip
    }
    grouped: dict[tuple[str, str, str], list[tuple[ReleasePeriod, bytes]]] = defaultdict(list)
    payloads: dict[bytes, dict[str, object]] = {}
    outcomes: dict[bytes, StandingOutcome] = {}
    for period in periods:
        if period.category_key in skip:
            continue
        payload = period.outcome.payload()
        digest = hashlib.sha256(
            json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
        ).digest()
        payloads.setdefault(digest, payload)
        outcomes.setdefault(digest, period.outcome)
        grouped[period.edition, period.category_key, period.criterion.value].append((period, digest))

    title_ids = await _record_ids(session, kind, [key for key in grouped if key not in existing])
    changed: list[tuple[TimelineTitle, list[tuple[ReleasePeriod, bytes]]]] = []
    replaced_ids: list[int] = []
    revived: set[int] = set()
    for key, entries in grouped.items():
        record_rebuild_checkpoint("preparing release timelines")
        # Include the boundaries and the outcome. Sort the hashes so calculator
        # iteration order never forces a rewrite of an otherwise identical title.
        rows = [
            hashlib.sha256(
                json.dumps(
                    [
                        period.current,
                        period.held_from.isoformat() if period.held_from else None,
                        period.held_until.isoformat() if period.held_until else None,
                        period.releases,
                        digest.hex(),
                    ],
                    separators=(",", ":"),
                ).encode()
            ).digest()
            for period, digest in entries
        ]
        fingerprint = hashlib.sha256(b"".join(sorted(rows))).digest()
        title = existing.pop(key, None)
        if title is None:
            edition, category, criterion = key
            title = TimelineTitle(
                id=title_ids[key],
                build_kind=kind,
                edition=edition,
                category_key=category,
                base_title=criterion,
                fingerprint=fingerprint,
            )
            session.add(title)
        elif title.fingerprint == fingerprint:
            continue
        else:
            if not title.fingerprint:
                revived.add(title.id)
            title.fingerprint = fingerprint
            replaced_ids.append(title.id)
        changed.append((title, entries))

    retired = [title for title in existing.values() if title.fingerprint]
    if not changed and not retired:
        return ()
    for title in retired:
        # Preserve the title ID if this category gains eligible builds again.
        title.fingerprint = b""
    await session.flush()
    # Outcomes are shared across kinds. Serialize interning and garbage collection
    # so another publisher cannot adopt an outcome while we remove its last use.
    await session.execute(select(func.pg_advisory_xact_lock(func.hashtextextended("record-timeline-outcomes", 0))))
    orphan_candidates: set[int] = set()
    previous: dict[int, set[tuple[int, _Releases]]] = defaultdict(set)
    for chunk in batched((*replaced_ids, *(title.id for title in retired)), 1000, strict=False):
        for model in (TimelinePeriod, TimelineCurrent):
            removed = await session.execute(
                delete(model)
                .where(model.title_id.in_(chunk))
                .returning(model.title_id, model.outcome_id, model.releases)
            )
            for title_id, outcome_id, releases in removed:
                orphan_candidates.add(outcome_id)
                if model is TimelineCurrent:
                    previous[title_id].add((outcome_id, tuple(releases) if releases is not None else None))

    wanted = {digest for _, entries in changed for _, digest in entries}
    outcome_ids: dict[bytes, int] = {}
    for chunk in batched(wanted, 1000, strict=False):
        record_rebuild_checkpoint("publishing release outcomes")
        rows = await session.execute(
            select(TimelineOutcome.digest, TimelineOutcome.id).where(TimelineOutcome.digest.in_(chunk))
        )
        outcome_ids.update((digest, id_) for digest, id_ in rows)
        missing = [{"digest": digest, "payload": payloads[digest]} for digest in chunk if digest not in outcome_ids]
        if missing:
            rows = (
                await session.execute(
                    insert(TimelineOutcome).returning(TimelineOutcome.digest, TimelineOutcome.id), missing
                )
            ).all()
            outcome_ids.update((digest, id_) for digest, id_ in rows)
            builds = [
                {"outcome_id": id_, "build_id": build_id, "tied": tied}
                for digest, id_ in rows
                for build_id, tied in {
                    **dict.fromkeys(outcomes[digest].ties, True),
                    **dict.fromkeys(outcomes[digest].holder_build_ids, False),
                }.items()
            ]
            if builds:
                await session.execute(insert(TimelineOutcomeBuild), builds)

    current: list[dict[str, object]] = []
    history: list[dict[str, object]] = []
    current_by_title: dict[int, set[tuple[int, _Releases]]] = defaultdict(set)
    for title, entries in changed:
        for period, digest in entries:
            ranges = (
                tuple(Range(start, stop) for start, stop in period.releases) if period.releases is not None else None
            )
            outcome_id = outcome_ids[digest]
            values: dict[str, object] = {
                "title_id": title.id,
                "outcome_id": outcome_id,
                "releases": MultiRange(ranges) if ranges is not None else None,
            }
            if period.current:
                current.append(values)
                current_by_title[title.id].add((outcome_id, ranges))
            else:
                history.append({**values, "held_during": Range(period.held_from, period.held_until)})
    record_rebuild_checkpoint("writing release timeline periods")
    if current:
        await session.execute(insert(TimelineCurrent), current)
    if history:
        await session.execute(insert(TimelinePeriod), history)
    known = {outcome_ids[digest]: outcome for digest, outcome in outcomes.items() if digest in outcome_ids}
    changes = await _standing_changes(
        session,
        {title.id: RecordCriterion(title.base_title) for title in (*(title for title, _ in changed), *retired)},
        previous,
        current_by_title,
        known,
        revived=revived,
        frontier_baselined=frontier_baselined,
    )
    # Archive after comparing, so a revived frontier title finds its last awarded performances.
    if run is not None:
        await _archive_standings(session, run, previous, current_by_title)

    for chunk in batched(orphan_candidates - set(outcome_ids.values()), 1000, strict=False):
        await session.execute(
            delete(TimelineOutcome).where(
                TimelineOutcome.id.in_(chunk),
                ~exists().where(TimelineCurrent.outcome_id == TimelineOutcome.id),
                ~exists().where(TimelinePeriod.outcome_id == TimelineOutcome.id),
                ~exists().where(TimelinePublishedOutcome.outcome_id == TimelineOutcome.id),
            )
        )
    return changes


async def _record_ids(
    session: AsyncSession, kind: BuildKind, keys: Sequence[tuple[str, str, str]]
) -> dict[tuple[str, str, str], int]:
    """Choose IDs for new titles that keep their record's public ID.

    A title takes its all-time record's ID, or the lowest ID among its other records.
    A title without records draws from the records' sequence, so IDs never collide.
    """
    ids: dict[tuple[str, str, str], int] = {}
    by_category = {(key[1], RecordCriterion(key[2])): key for key in keys}
    for chunk in batched(by_category, 1000, strict=False):
        rows = await session.execute(
            select(Record.category_key, Record.criterion, Record.id)
            .ext(distinct_on(Record.category_key, Record.criterion))
            .where(Record.build_kind == kind, tuple_(Record.category_key, Record.criterion).in_(chunk))
            .order_by(Record.category_key, Record.criterion, Record.version_id.is_not(None), Record.id)
        )
        ids.update((by_category[category, criterion], id_) for category, criterion, id_ in rows)
    missing = [key for key in keys if key not in ids]
    if missing:
        fresh = await session.scalars(
            select(func.nextval(literal_column("'record_titles_id_seq'"))).select_from(
                func.generate_series(1, len(missing))
            )
        )
        ids.update(zip(missing, fresh, strict=True))
    return ids


async def _archive_standings(
    session: AsyncSession,
    run: ComputationRun,
    previous: dict[int, set[tuple[int, _Releases]]],
    current: dict[int, set[tuple[int, _Releases]]],
) -> None:
    changed = sorted(
        title_id for title_id in previous.keys() | current.keys() if previous.get(title_id) != current.get(title_id)
    )
    for chunk in batched(changed, 1000, strict=False):
        record_rebuild_checkpoint("archiving release standings")
        versions = await session.execute(
            insert(TimelinePublication).returning(TimelinePublication.id, TimelinePublication.title_id),
            [{"title_id": title_id, "run_id": run.id, "published_at": run.completed_at} for title_id in chunk],
        )
        states = [
            {
                "publication_id": publication_id,
                "outcome_id": outcome_id,
                "releases": MultiRange(ranges) if ranges is not None else None,
            }
            for publication_id, title_id in versions
            for outcome_id, ranges in current.get(title_id, ())
        ]
        if states:
            await session.execute(insert(TimelinePublishedOutcome), states)


async def _standing_changes(
    session: AsyncSession,
    titles: dict[int, RecordCriterion],
    previous: dict[int, set[tuple[int, _Releases]]],
    current: dict[int, set[tuple[int, _Releases]]],
    known: dict[int, StandingOutcome],
    *,
    revived: set[int],
    frontier_baselined: bool,
) -> tuple[RecordChange, ...]:
    """Compare each title's current standing before and after, scope by scope.

    Releases sharing a change form one `RecordChange`; all-time changes have no releases.
    A release a title newly covers is compared with the nearest release it covered
    before, so a new Minecraft release whose holders match the last one changes nothing.
    """
    missing = {id_ for rows in previous.values() for id_, _ in rows} - known.keys()
    for chunk in batched(missing, 1000, strict=False):
        rows = await session.execute(
            select(TimelineOutcome.id, TimelineOutcome.payload).where(TimelineOutcome.id.in_(chunk))
        )
        known.update((id_, StandingOutcome.from_payload(payload)) for id_, payload in rows)
    entrants = await _last_frontier_entrants(
        session, [id_ for id_ in revived if titles.get(id_) is RecordCriterion.FRONTIER]
    )
    changes: list[RecordChange] = []
    for title_id, criterion in sorted(titles.items()):
        before = _by_scope(previous.get(title_id, ()), known)
        after = _by_scope(current.get(title_id, ()), known)
        covered = sorted(scope for scope in before if scope is not None)
        grouped: dict[tuple[RecordChangeKind, tuple[int, ...], tuple[int, ...], tuple[FrontierGain, ...]], list[int]]
        grouped = defaultdict(list)
        for scope in sorted(before.keys() | after.keys(), key=lambda scope: -1 if scope is None else scope):
            old, new = before.get(scope), after.get(scope)
            if old is None and new is not None and scope is not None and covered:
                # Releases have increasing IDs, so the nearest covered one is the closest release.
                old = before[min(covered, key=lambda id_: (abs(id_ - scope), -id_))]
            change = _change(
                old,
                new,
                revived=title_id in revived,
                frontier=criterion is RecordCriterion.FRONTIER,
                frontier_baselined=frontier_baselined,
                entrants=entrants.get(title_id, ()),
            )
            if change is None:
                continue
            if scope is None:
                changes.append(RecordChange(title_id, *change, releases=None))
            else:
                grouped[change].append(scope)
        changes.extend(RecordChange(title_id, *change, releases=tuple(ids)) for change, ids in grouped.items())
    return tuple(changes)


def _by_scope(
    rows: Iterable[tuple[int, _Releases]], outcomes: dict[int, StandingOutcome]
) -> dict[int | None, StandingOutcome]:
    scopes: dict[int | None, StandingOutcome] = {}
    for outcome_id, releases in rows:
        if releases is None:
            scopes[None] = outcomes[outcome_id]
        else:
            for id_ in _release_ids(releases):
                scopes[id_] = outcomes[outcome_id]
    return scopes


def _change(
    old: StandingOutcome | None,
    new: StandingOutcome | None,
    *,
    revived: bool,
    frontier: bool,
    frontier_baselined: bool,
    entrants: Sequence[tuple[int, int | None, tuple[int | None, ...]]],
) -> tuple[RecordChangeKind, tuple[int, ...], tuple[int, ...], tuple[FrontierGain, ...]] | None:
    """Classify one scope's change, keeping the per-record publication's rules."""
    previous = old.holder_build_ids if old is not None else ()
    if new is None:
        if old is None or (frontier and not frontier_baselined):
            return None
        return RecordChangeKind.RETIRED, previous, (), ()
    holders = new.holder_build_ids
    if frontier:
        if not frontier_baselined or new.frontier is None:
            return None
        points = old.frontier.points if old is not None and old.frontier is not None else ()
        eligible = (
            ((id_, p.volume, p.timings) for p in points for id_ in (*p.holder_ids, *p.tied_ids))
            if old is not None
            else entrants
        )
        gains = FrontierGain.compare(points, new.frontier.points, eligible)
        return (RecordChangeKind.FRONTIER_CHANGED, previous, holders, gains) if gains else None
    if old is None:
        return (RecordChangeKind.REVIVED if revived else RecordChangeKind.APPEARED), (), holders, ()
    return (RecordChangeKind.HOLDERS_CHANGED, previous, holders, ()) if previous != holders else None


async def _last_frontier_entrants(
    session: AsyncSession, title_ids: Collection[int]
) -> dict[int, tuple[tuple[int, int | None, tuple[int | None, ...]], ...]]:
    """Return the performances each title last awarded, for frontier titles that revive.

    A revived frontier title has no previous standing, so builds regaining a
    performance they held before its retirement are found in its archive.
    """
    if not title_ids:
        return {}
    last = (
        select(TimelinePublication.id)
        .where(
            TimelinePublication.title_id == TimelineTitle.id,
            exists().where(TimelinePublishedOutcome.publication_id == TimelinePublication.id),
        )
        .order_by(TimelinePublication.id.desc())
        .limit(1)
        .correlate(TimelineTitle)
        .scalar_subquery()
    )
    rows = await session.execute(
        select(TimelineTitle.id, TimelineOutcome.payload)
        .select_from(TimelineTitle)
        .join(TimelinePublishedOutcome, TimelinePublishedOutcome.publication_id == last)
        .join(TimelineOutcome, TimelineOutcome.id == TimelinePublishedOutcome.outcome_id)
        .where(TimelineTitle.id.in_(title_ids))
    )
    entrants: dict[int, set[tuple[int, int | None, tuple[int | None, ...]]]] = defaultdict(set)
    for title_id, payload in rows:
        if (resolution := StandingOutcome.from_payload(payload).frontier) is not None:
            entrants[title_id].update(
                (id_, p.volume, p.timings) for p in resolution.points for id_ in (*p.holder_ids, *p.tied_ids)
            )
    return {title_id: tuple(sorted(found, key=repr)) for title_id, found in entrants.items()}


async def release_outcome_at(
    session: AsyncSession,
    *,
    kind: BuildKind,
    category_key: str,
    criterion: RecordCriterion,
    version_id: int,
    at: datetime | None = None,
) -> StandingOutcome | None:
    """Return a release's current outcome, or its reconstructed outcome at a UTC instant."""
    query = _release_rows(version_id, at).where(
        TimelineTitle.build_kind == kind,
        TimelineTitle.category_key == category_key,
        TimelineTitle.base_title == criterion,
    )
    row = (await session.execute(query)).one_or_none()
    return StandingOutcome.from_payload(row.payload) if row is not None else None


async def title_standing(
    session: AsyncSession,
    *,
    title_id: int,
    version: str,
    at: datetime | None = None,
    as_published_at: datetime | None = None,
) -> TitleStanding | None:
    """Return a title's standing in a scope, with its holder history when read as current.

    `version` is `all_time`, a version ID or an alias name of the title's edition. A
    current standing without holders keeps its history and, once archived, when it
    retired. Return None for an unknown title or scope, or when nothing was held at
    `at` or published by `as_published_at`.
    """
    title = await session.get(TimelineTitle, title_id)
    if title is None:
        return None
    release = await _resolve_scope(session, title.edition, version)
    if release is False:
        return None
    version_id = release.id if release is not None else None
    if as_published_at is not None:
        published = await _published_standing(session, title, release, as_published_at)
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
    standing = _standing(title, StandingOutcome.from_payload(payload) if payload else StandingOutcome(), release)
    if at is not None:
        return await _name(session, standing)
    changed_at = await session.scalar(
        select(func.max(TimelinePublication.published_at)).where(TimelinePublication.title_id == title_id)
    )
    standing = replace(
        standing,
        history=await _history(session, title, release),
        changed_at=changed_at.to_stdlib() if changed_at is not None else None,
    )
    if payload is None:
        standing = await _retirement(session, standing)
    return await _name(session, standing)


async def _resolve_scope(session: AsyncSession, edition: str, version: str) -> Version | Literal[False] | None:
    """Return the release a scope key names, None for all-time, or False when it names none."""
    if version == RecordVersionShortcut.ALL_TIME:
        return None
    if fullmatch(r"[0-9]{1,5}", version):
        release = await session.get(Version, int(version))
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
        old = _standing(title, StandingOutcome.from_payload(payload), release)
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


async def _retirement(session: AsyncSession, standing: TitleStanding) -> TitleStanding:
    """Add when the scope lost its holders, from the first publication after the last one that had any."""
    previous = (
        select(TimelinePublication.id, TimelinePublication.published_at)
        .join(TimelinePublishedOutcome, TimelinePublishedOutcome.publication_id == TimelinePublication.id)
        .where(
            TimelinePublication.title_id == standing.title_id,
            in_scope(TimelinePublishedOutcome, standing.version_id),
        )
        .order_by(TimelinePublication.id.desc())
        .limit(1)
        .subquery()
    )
    row = (
        await session.execute(
            select(TimelinePublication.published_at, previous.c.published_at)
            .join(previous, TimelinePublication.id > previous.c.id)
            .where(TimelinePublication.title_id == standing.title_id)
            .order_by(TimelinePublication.id)
            .limit(1)
        )
    ).one_or_none()
    if row is None:
        return standing
    retired_at, last_seen_at = row
    return replace(standing, retired_at=retired_at.to_stdlib(), previous_publication_at=last_seen_at.to_stdlib())


async def _published_standing(
    session: AsyncSession, title: TimelineTitle, release: Version | None, at: datetime
) -> TitleStanding | None:
    version_id = release.id if release is not None else None
    publication_id = await session.scalar(
        select(TimelinePublication.id)
        .where(TimelinePublication.title_id == title.id, TimelinePublication.published_at <= Instant(at))
        .order_by(TimelinePublication.published_at.desc(), TimelinePublication.id.desc())
        .limit(1)
    )
    if publication_id is None:
        return await _legacy_publication(session, title, release, at)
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
        _standing(title, StandingOutcome.from_payload(payload), release),
        published_at=published_at.to_stdlib(),
        publication_baseline=run_id is None,
    )


async def _legacy_publication(
    session: AsyncSession, title: TimelineTitle, release: Version | None, at: datetime
) -> TitleStanding | None:
    row = (
        await session.execute(
            select(RecordLedgerEntry, RecordDefinition)
            .join(Record, Record.id == RecordLedgerEntry.record_id)
            .join(RecordDefinition, RecordDefinition.id == RecordLedgerEntry.definition_id)
            .where(
                Record.version_id.is_not_distinct_from(release.id if release is not None else None),
                Record.build_kind == title.build_kind,
                Record.category_key == title.category_key,
                Record.criterion == title.base_title,
                RecordLedgerEntry.published_at <= Instant(at),
            )
            .order_by(RecordLedgerEntry.published_at.desc(), RecordLedgerEntry.id.desc())
            .limit(1)
        )
    ).one_or_none()
    if row is None:
        return None
    entry, definition = row
    frontier = FRONTIER.validate_python(entry.frontier).standings if entry.frontier else None
    outcome = StandingOutcome(
        tuple(
            StandingHolder(type_cast(int, holder["build_id"]), type_cast(dict[str, object], holder["metric_snapshot"]))
            for holder in entry.holders
        ),
        gaps=frontier.gaps if frontier is not None else (),
        frontier=replace(frontier, gaps=()) if frontier is not None else None,
    )
    published_at = entry.published_at.to_stdlib()
    return replace(
        _standing(title, outcome, release),
        catalogue_name=definition.catalogue_name,
        published_at=published_at,
        retired_at=published_at if entry.retired else None,
    )


async def _name(session: AsyncSession, standing: TitleStanding) -> TitleStanding:
    if standing.catalogue_name is not None:
        return standing
    (standing,) = await _name_standings(session, (standing,))
    return standing


async def release_runs(session: AsyncSession, title_id: int) -> tuple[ReleaseRun, ...]:
    """Return a title's runs of releases with the same current outcome, newest first.

    Holders are left for the caller to describe.
    """
    title = await session.get(TimelineTitle, title_id)
    if title is None:
        return ()
    rows = await session.execute(
        select(Version, TimelineCurrent.outcome_id, TimelineOutcome.payload)
        .outerjoin(
            TimelineCurrent,
            and_(
                TimelineCurrent.title_id == title_id,
                TimelineCurrent.releases.contains(cast(Version.id, Integer)),
            ),
        )
        .outerjoin(TimelineOutcome, TimelineOutcome.id == TimelineCurrent.outcome_id)
        .where(Version.edition == title.edition)
        .order_by(Version.major_version.desc(), Version.minor_version.desc(), Version.patch_number.desc())
    )
    runs: list[ReleaseRun] = []
    previous = None
    for release, outcome_id, payload in rows:
        if outcome_id is None:
            previous = None
            continue
        number = RecordRelease(release.id, *release.number)
        if outcome_id == previous:
            runs[-1] = replace(runs[-1], releases=(*runs[-1].releases, number))
        else:
            standing = _standing(title, StandingOutcome.from_payload(payload), release)
            runs.append(ReleaseRun((number,), standing.holder_build_ids, standing.metrics))
        previous = outcome_id
    return tuple(runs)


async def title_criteria(session: AsyncSession, title_id: int) -> tuple[RecordCriterionTab, ...]:
    """Return every title of the title's category, including itself, in criterion order."""
    title = aliased(TimelineTitle)
    titles = (
        await session.scalars(
            select(TimelineTitle)
            .join(
                title,
                and_(title.build_kind == TimelineTitle.build_kind, title.category_key == TimelineTitle.category_key),
            )
            .where(title.id == title_id)
        )
    ).all()
    names = await _names(session, [each.id for each in titles])
    order = list(RecordCriterion)
    return tuple(
        sorted(
            (
                RecordCriterionTab(each.id, RecordCriterion(each.base_title), name)
                for each in titles
                if (name := names.get(each.id)) is not None
            ),
            key=lambda tab: order.index(tab.criterion),
        )
    )


async def _name_standings(session: AsyncSession, standings: tuple[TitleStanding, ...]) -> tuple[TitleStanding, ...]:
    names = await _names(session, [standing.title_id for standing in standings])
    return tuple(
        replace(standing, catalogue_name=name) if (name := names.get(standing.title_id)) is not None else standing
        for standing in standings
    )


async def _names(session: AsyncSession, title_ids: Collection[int]) -> dict[int, CatalogueName]:
    titles = await title_definitions(session, title_ids)
    return {
        title.id: definition.name_for_category(title.category_key, title.base_title)
        for title, definition in titles.values()
    }


async def title_definitions(
    session: AsyncSession, title_ids: Collection[int]
) -> dict[int, tuple[TimelineTitle, RecordDefinition]]:
    """Return each title with the latest wording of its records, preferring all-time."""
    if not title_ids:
        return {}
    definition_ids = (
        select(RecordDefinition.id)
        .join(Record, Record.id == RecordDefinition.record_id)
        .where(
            Record.build_kind == TimelineTitle.build_kind,
            Record.category_key == TimelineTitle.category_key,
            Record.criterion == TimelineTitle.base_title,
        )
        .order_by(Record.version_id.is_not(None), RecordDefinition.id.desc())
        .limit(1)
        .correlate(TimelineTitle)
        .scalar_subquery()
    )
    rows = await session.execute(
        select(TimelineTitle, RecordDefinition)
        .join(RecordDefinition, RecordDefinition.id == definition_ids)
        .where(TimelineTitle.id.in_(title_ids))
    )
    return {title.id: (title, definition) for title, definition in rows}


@dataclass(slots=True)
class _Standing:
    """Where one build has one standing on a title now, and when it held the title."""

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


async def build_titles(session: AsyncSession, build_ids: Collection[int]) -> dict[int, BuildRecords]:
    """Return the titles each build holds, ties or held, each once with its scopes.

    A build holds a title where a current outcome lists it as a holder, and held it
    where a reconstructed period did. A title held before but in no scope now is former.
    """
    if not build_ids:
        return {}
    held: dict[tuple[int, int, bool], _Standing] = defaultdict(_Standing)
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
    for build_id, tied, title_id, releases, during in await session.execute(current.union_all(past)):
        standing = held[build_id, title_id, tied]
        if during is not None:
            assert during.lower is not None
            standing.periods.append((during.lower, during.upper, releases is None))
        elif releases is None:
            standing.all_time = True
        else:
            standing.releases.update(_release_ids(releases))
    if not held:
        return {}
    titles = await title_definitions(session, {title_id for _, title_id, _ in held})
    versions = {version.id: version for version in await session.scalars(select(Version))}
    catalogue = ReleaseCatalogue(version.release for version in versions.values())
    aliases: dict[int, list[str]] = defaultdict(list)
    for name, version_id in await session.execute(
        select(RecordVersionAlias.name, RecordVersionAlias.version_id)
        .where(RecordVersionAlias.version_id.is_not(None))
        .order_by(RecordVersionAlias.name != RecordVersionShortcut.UP_TO_DATE, RecordVersionAlias.name)
    ):
        aliases[type_cast(int, version_id)].append(name)

    found: dict[int, dict[str, list[BuildTitle]]] = defaultdict(lambda: defaultdict(list))
    for (build_id, title_id, tied), standing in held.items():
        if (named := titles.get(title_id)) is None:
            continue
        title, definition = named
        current = standing.all_time or bool(standing.releases)
        since, until = (None, None) if tied else standing.dates(current=current)
        newest = max(
            (versions[id_] for id_ in standing.releases if id_ in versions and not standing.all_time),
            key=lambda version: version.number,
            default=None,
        )
        found[build_id]["tied" if tied else "held" if current else "former"].append(
            BuildTitle(
                title.id,
                definition.name_for_category(title.category_key, title.base_title),
                RecordCriterion(title.base_title),
                type_cast(Edition, title.edition),
                all_time=standing.all_time,
                aliases=tuple(name for id_ in sorted(standing.releases) for name in aliases.get(id_, ())),
                releases=catalogue.ranges(versions[id_].name for id_ in standing.releases if id_ in versions),
                since=since,
                until=until,
                retired=not title.fingerprint,
                release=None if newest is None else RecordRelease(newest.id, *newest.number),
            )
        )
    return {
        build_id: BuildRecords(
            *(
                tuple(sorted(groups[group], key=lambda t: (t.catalogue_name.inline, t.record_id)))
                for group in ("held", "former", "tied")
            )
        )
        for build_id, groups in found.items()
    }


def _release_ids(releases: Sequence[Range[int]]) -> Iterator[int]:
    # PostgreSQL stores integer ranges in their canonical half-open form.
    for run in releases:
        assert run.lower is not None and run.upper is not None
        yield from range(run.lower, run.upper)


def standing_rows(scope: frozenset[int] | None) -> Select[TimelineTitle, dict[str, object], Version | None]:
    """Select every title's current outcome in a scope, with the release it is read at.

    `scope` is None for all-time, otherwise the releases to read; a title is read at the
    one in its edition. Callers filter and order the rows, then pass them to `describe_standings`.
    """
    current = TimelineCurrent
    statement = (
        select(TimelineTitle, TimelineOutcome.payload, Version)
        .select_from(current)
        .join(TimelineTitle, TimelineTitle.id == current.title_id)
        .join(TimelineOutcome, TimelineOutcome.id == current.outcome_id)
    )
    if scope is None:
        all_time = statement.outerjoin(Version, false()).where(current.releases.is_(None))
        return type_cast(Select[TimelineTitle, dict[str, object], Version | None], all_time)
    releases = statement.join(
        Version,
        and_(
            Version.id.in_(scope),
            Version.edition == TimelineTitle.edition,
            current.releases.contains(cast(Version.id, Integer)),
        ),
    )
    return type_cast(Select[TimelineTitle, dict[str, object], Version | None], releases)


async def describe_standings(
    session: AsyncSession, rows: Sequence[tuple[TimelineTitle, dict[str, object], Version | None]]
) -> tuple[TitleStanding, ...]:
    """Build named standings from `standing_rows`, with when each changed and when its holders began.

    Raise `DataIntegrityError` for a title without a name.
    """
    standings = tuple(
        _standing(title, StandingOutcome.from_payload(payload), release) for title, payload, release in rows
    )
    if not standings:
        return ()
    ids = {standing.title_id for standing in standings}
    names = await _names(session, ids)
    if unnamed := sorted(ids - names.keys()):
        msg = "A record title has no name."
        raise DataIntegrityError(msg, context={"record_ids": unnamed})
    changed = dict(
        (
            await session.execute(
                select(TimelinePublication.title_id, func.max(TimelinePublication.published_at))
                .where(TimelinePublication.title_id.in_(ids))
                .group_by(TimelinePublication.title_id)
            )
        )
        .tuples()
        .all()
    )
    pending = set(await session.scalars(select(RecordRecomputeQueueItem.build_kind).distinct()))
    since = await _holders_since(session, ids, {s.version_id for s in standings if s.version_id is not None})
    return tuple(
        replace(
            standing,
            catalogue_name=names[standing.title_id],
            changed_at=at.to_stdlib() if (at := changed.get(standing.title_id)) is not None else None,
            holder_since=since.get((standing.title_id, standing.version_id)),
            refresh_pending=standing.build_kind in pending,
        )
        for standing in standings
    )


async def _holders_since(
    session: AsyncSession, title_ids: Collection[int], version_ids: Collection[int]
) -> dict[tuple[int, int | None], datetime]:
    """When each open holder period began, all-time and at each of `version_ids`.

    A release's period starts no earlier than the release itself.
    """
    period = TimelinePeriod
    held_from = func.min(
        func.greatest(func.lower(period.held_during), Version.released_at, type_=DateTime(timezone=True))
    )
    rows = await session.execute(
        select(period.title_id, Version.id, held_from)
        .outerjoin(Version, and_(Version.id.in_(version_ids), period.releases.contains(cast(Version.id, Integer))))
        .where(
            period.title_id.in_(title_ids),
            func.upper_inf(period.held_during),
            or_(period.releases.is_(None), Version.id.is_not(None)),
        )
        .group_by(period.title_id, Version.id)
    )
    return {(title_id, version_id): since for title_id, version_id, since in rows}


def _standing(title: TimelineTitle, outcome: StandingOutcome, release: Version | None) -> TitleStanding:
    first = outcome.holders[0] if outcome.holders else None
    return TitleStanding(
        title.id,
        release.id if release is not None else None,
        type_cast(Edition, title.edition),
        BuildKind(title.build_kind),
        title.category_key,
        RecordCriterion(title.base_title),
        outcome,
        metrics=holder_metrics(title.build_kind, first.measurement) if first is not None else {},
        release=RecordRelease(release.id, *release.number) if release is not None else None,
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
