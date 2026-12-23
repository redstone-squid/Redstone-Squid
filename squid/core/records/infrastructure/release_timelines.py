"""Publish release-specific outcomes and archive the results they replace."""

import hashlib
import json
from collections import defaultdict
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass
from itertools import batched

from sqlalchemy import (
    BigInteger,
    all_,
    any_,
    delete,
    exists,
    func,
    insert,
    literal,
    select,
    update,
)
from sqlalchemy.dialects.postgresql import ARRAY, MultiRange, Range
from sqlalchemy.ext.asyncio import AsyncSession

from squid.core.records.application.computation.progress import record_rebuild_checkpoint
from squid.core.records.application.computation.release_history import ReleasePeriod
from squid.core.records.application.results import RecordOutcome
from squid.core.records.domain import BuildKind, RecordCriterion
from squid.core.records.domain.build_records import headline_titles
from squid.core.records.domain.categories import CategoryIdentity
from squid.core.records.domain.events import FrontierGain, RecordChange, RecordChangeKind
from squid.core.records.infrastructure.categories import category_ids
from squid.core.records.infrastructure.reads import release_ids
from squid.core.records.models import (
    ComputationRun,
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
)

type _Releases = tuple[Range[int], ...] | None
"""Stored release runs, or None for all-time."""

type _Result = tuple[int, _Releases]
"""An outcome ID and the releases it covers."""

type _TitlePeriods = list[tuple[ReleasePeriod, bytes]]
"""A title's periods, each with the digest of its outcome."""


@dataclass(frozen=True, slots=True)
class _CurrentResults:
    """The current results of each rewritten title, before and after."""

    before: dict[int, set[_Result]]
    after: dict[int, set[_Result]]

    def changed(self) -> set[int]:
        """Titles whose results differ, including those that gain their first or lose their last."""
        return {id_ for id_ in self.before.keys() | self.after.keys() if self.before.get(id_) != self.after.get(id_)}


class _SharedOutcomes:
    """Outcomes stored once each and shared by titles of every kind.

    Hold `lock` from before the first use of an outcome is removed until the transaction
    ends, so another publisher cannot adopt an outcome while its last use is removed.
    """

    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._computed: dict[bytes, RecordOutcome] = {}
        self._ids: dict[bytes, int] = {}

    def add(self, outcome: RecordOutcome) -> bytes:
        """Remember a computed outcome for `intern`, returning its digest."""
        digest = _digest(outcome.payload())
        self._computed.setdefault(digest, outcome)
        return digest

    async def lock(self) -> None:
        await self._session.execute(
            select(func.pg_advisory_xact_lock(func.hashtextextended("record-timeline-outcomes", 0)))
        )

    async def intern(self, digests: Collection[bytes]) -> dict[bytes, int]:
        """Return the IDs of added outcomes, storing those that are new with their holders and ties."""
        for chunk in batched(digests, 1000, strict=False):
            record_rebuild_checkpoint("publishing release outcomes")
            rows = await self._session.execute(
                select(TimelineOutcome.digest, TimelineOutcome.id).where(TimelineOutcome.digest.in_(chunk))
            )
            self._ids.update((digest, id_) for digest, id_ in rows)
            missing = [
                {"digest": digest, "payload": self._computed[digest].payload()}
                for digest in chunk
                if digest not in self._ids
            ]
            if not missing:
                continue
            rows = (
                await self._session.execute(
                    insert(TimelineOutcome).returning(TimelineOutcome.digest, TimelineOutcome.id), missing
                )
            ).all()
            self._ids.update((digest, id_) for digest, id_ in rows)
            builds = [
                {"outcome_id": id_, "build_id": build_id, "tied": tied}
                for digest, id_ in rows
                for build_id, tied in {
                    **dict.fromkeys(self._computed[digest].ties, True),
                    **dict.fromkeys(self._computed[digest].holder_build_ids, False),
                }.items()
            ]
            if builds:
                await self._session.execute(insert(TimelineOutcomeBuild), builds)
        return self._ids

    async def load(self, ids: Collection[int]) -> dict[int, RecordOutcome]:
        """Return the outcomes with these IDs, reading only those `intern` did not store or find."""
        known = {id_: self._computed[digest] for digest, id_ in self._ids.items()}
        for chunk in batched(set(ids) - known.keys(), 1000, strict=False):
            rows = await self._session.execute(
                select(TimelineOutcome.id, TimelineOutcome.payload).where(TimelineOutcome.id.in_(chunk))
            )
            known.update((id_, RecordOutcome.from_payload(payload)) for id_, payload in rows)
        return known

    async def delete_unused(self, candidates: Collection[int]) -> None:
        """Delete the candidates that no title or archived result refers to any more."""
        for chunk in batched(set(candidates) - set(self._ids.values()), 1000, strict=False):
            await self._session.execute(
                delete(TimelineOutcome).where(
                    TimelineOutcome.id.in_(chunk),
                    ~exists().where(TimelineCurrent.outcome_id == TimelineOutcome.id),
                    ~exists().where(TimelinePeriod.outcome_id == TimelineOutcome.id),
                    ~exists().where(TimelinePublishedOutcome.outcome_id == TimelineOutcome.id),
                )
            )


async def replace_release_timelines(
    session: AsyncSession,
    kind: BuildKind,
    periods: Sequence[ReleasePeriod],
    categories: Collection[CategoryIdentity] | None = None,
    *,
    skip: Collection[CategoryIdentity] = (),
    run: ComputationRun | None = None,
    frontier_baselined: bool = True,
    restore_all_time: bool = False,
) -> tuple[RecordChange, ...]:
    """Replace the titles of `categories`, or every title of the kind when None.

    A title among them without periods retires. Categories in `skip`, which a newer
    batch has published, are left as they are. Changed results are archived for
    the accepted `run`, and the titles take its input generation. Return how each
    changed title's current result changed, by scope; frontier gains are left out
    until the kind's frontier is baselined. With `restore_all_time`, adding a missing
    all-time result to an existing title produces no record change. Builds that held or
    hold a changed result get their headline titles recomputed, every holder when
    `categories` is None.
    """
    ids = await category_ids(session, kind, {*(period.category for period in periods), *(categories or ()), *skip})
    keys = None if categories is None else {ids[category] for category in categories}
    skipped = {ids[category] for category in skip}
    if run is not None:
        # Bind the IDs as arrays: a full batch can name more categories than PostgreSQL has parameters.
        replaced = update(TimelineTitle).where(
            TimelineTitle.build_kind == kind,
            TimelineTitle.category_id != all_(literal(sorted(skipped), type_=ARRAY(BigInteger))),
        )
        if keys is not None:
            replaced = replaced.where(TimelineTitle.category_id == any_(literal(sorted(keys), type_=ARRAY(BigInteger))))
        await session.execute(replaced.values(input_generation=run.input_generation))
    titles = await session.scalars(select(TimelineTitle).where(TimelineTitle.build_kind == kind))
    existing = {
        (title.category_id, title.base_title): title
        for title in titles
        if (keys is None or title.category_id in keys) and title.category_id not in skipped
    }
    outcomes = _SharedOutcomes(session)
    grouped: dict[tuple[int, str], _TitlePeriods] = defaultdict(list)
    for period in periods:
        if period.category not in skip:
            grouped[ids[period.category], period.criterion.value].append((period, outcomes.add(period.outcome)))

    changed: list[tuple[TimelineTitle, _TitlePeriods]] = []
    replaced_ids: list[int] = []
    unheld: list[int] = []
    for key, entries in grouped.items():
        record_rebuild_checkpoint("preparing release timelines")
        fingerprint = _fingerprint(entries)
        title = existing.pop(key, None)
        if title is None:
            category_id, criterion = key
            title = TimelineTitle(
                build_kind=kind,
                edition=entries[0][0].edition,
                category_id=category_id,
                base_title=criterion,
                fingerprint=fingerprint,
                input_generation=run.input_generation if run is not None else None,
            )
            session.add(title)
        elif title.fingerprint == fingerprint:
            continue
        else:
            if not title.fingerprint:
                unheld.append(title.id)
            title.fingerprint = fingerprint
            replaced_ids.append(title.id)
        changed.append((title, entries))

    retired = [title for title in existing.values() if title.fingerprint]
    if not changed and not retired:
        if categories is None:
            await _refresh_headlines(session, await _current_holders(session, kind))
        return ()
    for title in retired:
        # Preserve the title ID if this category gains eligible builds again.
        title.fingerprint = b""
    await session.flush()
    # A title without periods revives if it was ever published; otherwise it appears.
    revived: set[int] = set()
    if unheld:
        published = select(TimelinePublication.title_id).where(
            TimelinePublication.title_id == any_(literal(unheld, type_=ARRAY(BigInteger)))
        )
        revived.update(await session.scalars(published.distinct()))
    await outcomes.lock()
    released: set[int] = set()
    before: dict[int, set[_Result]] = defaultdict(set)
    for chunk in batched((*replaced_ids, *(title.id for title in retired)), 1000, strict=False):
        for model in (TimelinePeriod, TimelineCurrent):
            removed = await session.execute(
                delete(model)
                .where(model.title_id.in_(chunk))
                .returning(model.title_id, model.outcome_id, model.releases)
            )
            for title_id, outcome_id, releases in removed:
                released.add(outcome_id)
                if model is TimelineCurrent:
                    before[title_id].add((outcome_id, tuple(releases) if releases is not None else None))

    outcome_ids = await outcomes.intern({digest for _, entries in changed for _, digest in entries})
    results = _CurrentResults(before, await _write_periods(session, changed, outcome_ids))
    known = await outcomes.load({id_ for rows in before.values() for id_, _ in rows})
    changes = await _result_changes(
        session,
        {title.id: RecordCriterion(title.base_title) for title in (*(title for title, _ in changed), *retired)},
        results,
        known,
        revived=revived,
        frontier_baselined=frontier_baselined,
        restoring_all_time=set(replaced_ids) if restore_all_time else set(),
    )
    # Every build that held or holds a changed result may gain or lose a broader record.
    # A full batch rechecks every holder, which also fills a new or repaired table.
    holders = {
        build_id
        for title_id in results.changed()
        for outcome_id, _ in (*results.before.get(title_id, ()), *results.after.get(title_id, ()))
        for build_id in known[outcome_id].holder_build_ids
    }
    await _refresh_headlines(
        session, holders | await _current_holders(session, kind) if categories is None else holders
    )
    # Archive after comparing, so a revived frontier title finds its last awarded performances.
    if run is not None:
        await _archive_results(session, run, results, changes)
    await outcomes.delete_unused(released)
    return changes


def _digest(value: object) -> bytes:
    """Hash a JSON value independently of its key order. Digests are stored, so the encoding is fixed."""
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).digest()


def _fingerprint(entries: _TitlePeriods) -> bytes:
    """Hash a title's periods by their boundaries, releases and outcomes, to skip titles that are unchanged."""
    rows = [
        _digest(
            [
                period.current,
                period.held_from.isoformat() if period.held_from else None,
                period.held_until.isoformat() if period.held_until else None,
                period.releases,
                outcome.hex(),
            ]
        )
        for period, outcome in entries
    ]
    # Sort the hashes so calculator iteration order never forces a rewrite of an otherwise identical title.
    return hashlib.sha256(b"".join(sorted(rows))).digest()


async def _write_periods(
    session: AsyncSession, titles: Sequence[tuple[TimelineTitle, _TitlePeriods]], outcome_ids: dict[bytes, int]
) -> dict[int, set[_Result]]:
    """Store the periods of flushed titles and return each title's current results."""
    current: list[dict[str, object]] = []
    history: list[dict[str, object]] = []
    results: dict[int, set[_Result]] = defaultdict(set)
    for title, entries in titles:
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
                current.append({**values, "category_id": title.category_id, "criterion": title.base_title})
                results[title.id].add((outcome_id, ranges))
            else:
                history.append({**values, "held_during": Range(period.held_from, period.held_until)})
    record_rebuild_checkpoint("writing release timeline periods")
    if current:
        await session.execute(insert(TimelineCurrent), current)
    if history:
        await session.execute(insert(TimelinePeriod), history)
    return results


async def _current_holders(session: AsyncSession, kind: BuildKind) -> set[int]:
    holders = (
        select(TimelineOutcomeBuild.build_id)
        .join(TimelineCurrent, TimelineCurrent.outcome_id == TimelineOutcomeBuild.outcome_id)
        .join(TimelineTitle, TimelineTitle.id == TimelineCurrent.title_id)
        .where(TimelineTitle.build_kind == kind, ~TimelineOutcomeBuild.tied)
        .distinct()
    )
    return set(await session.scalars(holders))


async def _refresh_headlines(session: AsyncSession, build_ids: Collection[int]) -> None:
    """Recompute the headline titles of `build_ids` from their current results."""
    for chunk in batched(sorted(build_ids), 1000, strict=False):
        record_rebuild_checkpoint("marking headline records")
        ids = literal(list(chunk), type_=ARRAY(BigInteger))
        await session.execute(delete(TimelineHeadline).where(TimelineHeadline.build_id == any_(ids)))
        held: dict[int, list[tuple[int, str, CategoryIdentity, int | None]]] = defaultdict(list)
        rows = await session.execute(
            select(
                TimelineOutcomeBuild.build_id,
                TimelineCurrent.title_id,
                TimelineCurrent.criterion,
                TimelineCurrent.releases,
                RecordCategory,
            )
            .join(TimelineCurrent, TimelineCurrent.outcome_id == TimelineOutcomeBuild.outcome_id)
            .join(RecordCategory, RecordCategory.id == TimelineCurrent.category_id)
            .where(TimelineOutcomeBuild.build_id == any_(ids), ~TimelineOutcomeBuild.tied)
        )
        for build_id, title_id, criterion, releases, category in rows:
            identity = category.identity
            scopes = [None] if releases is None else release_ids(releases)
            held[build_id].extend((title_id, criterion, identity, scope) for scope in scopes)
        headlines = [
            {"build_id": build_id, "title_id": title_id}
            for build_id, titles in held.items()
            for title_id in headline_titles(titles)
        ]
        if headlines:
            await session.execute(insert(TimelineHeadline), headlines)


async def _archive_results(
    session: AsyncSession,
    run: ComputationRun,
    results: _CurrentResults,
    changes: Sequence[RecordChange],
) -> None:
    gains = {change.record_id for change in changes if set(change.holder_ids) - set(change.previous_holder_ids)}
    for chunk in batched(sorted(results.changed()), 1000, strict=False):
        record_rebuild_checkpoint("archiving release results")
        versions = await session.execute(
            insert(TimelinePublication).returning(TimelinePublication.id, TimelinePublication.title_id),
            [
                {
                    "title_id": title_id,
                    "run_id": run.id,
                    "published_at": run.completed_at,
                    "gains_holder": title_id in gains,
                }
                for title_id in chunk
            ],
        )
        states = [
            {
                "publication_id": publication_id,
                "outcome_id": outcome_id,
                "releases": MultiRange(ranges) if ranges is not None else None,
            }
            for publication_id, title_id in versions
            for outcome_id, ranges in results.after.get(title_id, ())
        ]
        if states:
            await session.execute(insert(TimelinePublishedOutcome), states)


async def _result_changes(
    session: AsyncSession,
    titles: dict[int, RecordCriterion],
    results: _CurrentResults,
    known: dict[int, RecordOutcome],
    *,
    revived: set[int],
    frontier_baselined: bool,
    restoring_all_time: set[int],
) -> tuple[RecordChange, ...]:
    """Compare each title's current result before and after, scope by scope.

    Releases sharing a change form one `RecordChange`; all-time changes have no releases.
    A release a title newly covers is compared with the nearest release it covered
    before, so a new Minecraft release whose holders match the last one changes nothing.
    """
    entrants = await _last_frontier_entrants(
        session, [id_ for id_ in revived if titles.get(id_) is RecordCriterion.FRONTIER]
    )
    changes: list[RecordChange] = []
    for title_id, criterion in sorted(titles.items()):
        before = _by_scope(results.before.get(title_id, ()), known)
        after = _by_scope(results.after.get(title_id, ()), known)
        covered = sorted(scope for scope in before if scope is not None)
        grouped: dict[tuple[RecordChangeKind, tuple[int, ...], tuple[int, ...], tuple[FrontierGain, ...]], list[int]]
        grouped = defaultdict(list)
        for scope in sorted(before.keys() | after.keys(), key=lambda scope: -1 if scope is None else scope):
            old, new = before.get(scope), after.get(scope)
            if scope is None and old is None and title_id in restoring_all_time:
                continue
            if old is None and new is not None and scope is not None and covered:
                # Releases have increasing IDs, so the nearest covered one is the closest release.
                release = scope
                old = before[min(covered, key=lambda id_: (abs(id_ - release), -id_))]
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


def _by_scope(rows: Iterable[_Result], outcomes: dict[int, RecordOutcome]) -> dict[int | None, RecordOutcome]:
    scopes: dict[int | None, RecordOutcome] = {}
    for outcome_id, releases in rows:
        if releases is None:
            scopes[None] = outcomes[outcome_id]
        else:
            for id_ in release_ids(releases):
                scopes[id_] = outcomes[outcome_id]
    return scopes


def _change(
    old: RecordOutcome | None,
    new: RecordOutcome | None,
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

    A revived frontier title has no previous result, so builds regaining a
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
        .where(TimelineTitle.id == any_(literal(list(title_ids), type_=ARRAY(BigInteger))))
    )
    entrants: dict[int, set[tuple[int, int | None, tuple[int | None, ...]]]] = defaultdict(set)
    for title_id, payload in rows:
        if (resolution := RecordOutcome.from_payload(payload).frontier) is not None:
            entrants[title_id].update(
                (id_, p.volume, p.timings) for p in resolution.points for id_ in (*p.holder_ids, *p.tied_ids)
            )
    return {title_id: tuple(sorted(found, key=repr)) for title_id, found in entrants.items()}
