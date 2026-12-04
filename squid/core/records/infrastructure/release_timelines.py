"""Publish and query release-specific outcomes and dated holder periods."""

import hashlib
import json
from collections import defaultdict
from collections.abc import Collection, Sequence
from dataclasses import replace
from datetime import datetime
from itertools import batched
from typing import cast as type_cast

from sqlalchemy import (
    DateTime,
    Integer,
    Select,
    cast,
    delete,
    exists,
    func,
    insert,
    literal,
    literal_column,
    or_,
    select,
    tuple_,
)
from sqlalchemy.dialects.postgresql import MultiRange, Range, distinct_on
from sqlalchemy.ext.asyncio import AsyncSession
from whenever import Instant

from squid.core.builds.domain import ANY_DOOR_OPENING, DoorOpeningFilter
from squid.core.builds.infrastructure.listing import door_opening_conditions
from squid.core.pagination import Page, PageSelector
from squid.core.persistence.paging import KeysetOrder
from squid.core.records.application.computation.progress import record_rebuild_checkpoint
from squid.core.records.application.computation.release_history import ReleasePeriod
from squid.core.records.application.metrics import holder_metrics
from squid.core.records.application.models import (
    RecordHolderPeriod,
    RecordRelease,
    ReleaseStanding,
    StandingHolder,
    StandingOutcome,
)
from squid.core.records.domain import BuildKind, RecordCriterion
from squid.core.records.infrastructure.catalogue_order import (
    category_opening_flippable,
    category_order_key,
    door_opening,
)
from squid.core.records.infrastructure.frontier import FRONTIER
from squid.core.records.models import ComputationRun, Record, RecordDefinition, RecordLedgerEntry
from squid.core.records.timeline_models import (
    TimelineCurrent,
    TimelineOutcome,
    TimelineOutcomeBuild,
    TimelinePeriod,
    TimelinePublication,
    TimelinePublishedOutcome,
    TimelineTitle,
)
from squid.core.versions.domain import Edition
from squid.core.versions.models import Version

type _Releases = tuple[Range[int], ...] | None
"""Stored release runs, or None for all-time."""


async def replace_release_timelines(
    session: AsyncSession,
    kind: BuildKind,
    periods: Sequence[ReleasePeriod],
    keys: Collection[str] | None = None,
    *,
    run: ComputationRun | None = None,
) -> None:
    """Replace the titles of the category `keys`, or every title of the kind when None.

    A title among them without periods retires. Changed standings are archived for
    the accepted `run`.
    """
    titles = await session.scalars(select(TimelineTitle).where(TimelineTitle.build_kind == kind))
    existing = {
        (title.edition, title.category_key, title.base_title): title
        for title in titles
        if keys is None or title.category_key in keys
    }
    grouped: dict[tuple[str, str, str], list[tuple[ReleasePeriod, bytes]]] = defaultdict(list)
    payloads: dict[bytes, dict[str, object]] = {}
    outcomes: dict[bytes, StandingOutcome] = {}
    for period in periods:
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
            title.fingerprint = fingerprint
            replaced_ids.append(title.id)
        changed.append((title, entries))

    retired = [title for title in existing.values() if title.fingerprint]
    if not changed and not retired:
        return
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
                if model is TimelineCurrent and run is not None:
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
                if run is not None:
                    current_by_title[title.id].add((outcome_id, ranges))
            else:
                history.append({**values, "held_during": Range(period.held_from, period.held_until)})
    record_rebuild_checkpoint("writing release timeline periods")
    if current:
        await session.execute(insert(TimelineCurrent), current)
    if history:
        await session.execute(insert(TimelinePeriod), history)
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


async def release_standing(
    session: AsyncSession,
    *,
    title_id: int,
    version_id: int,
    at: datetime | None = None,
    as_published_at: datetime | None = None,
) -> ReleaseStanding | None:
    if as_published_at is not None:
        return await _published_standing(session, title_id, version_id, as_published_at)
    row = (await session.execute(_release_rows(version_id, at).where(TimelineTitle.id == title_id))).one_or_none()
    if row is None:
        return await _retired_standing(session, title_id, version_id) if at is None else None
    standing = await _describe_standing(
        session, _standing(row.TimelineTitle, StandingOutcome.from_payload(row.payload), version_id)
    )
    if at is not None:
        return standing
    period = TimelinePeriod
    held_from = func.greatest(func.lower(period.held_during), Version.released_at, type_=DateTime(timezone=True))
    held_until = func.upper(period.held_during, type_=DateTime(timezone=True))
    rows = await session.execute(
        select(held_from, held_until, TimelineOutcome.payload)
        .select_from(period)
        .join(TimelineOutcome, TimelineOutcome.id == period.outcome_id)
        .join(Version, Version.id == version_id)
        .where(
            period.title_id == title_id,
            period.releases.contains(cast(Version.id, Integer)),
            or_(held_until.is_(None), held_until > held_from),
        )
        .order_by(held_from)
    )
    history: list[RecordHolderPeriod] = []
    for since, until, outcome in rows:
        old = _standing(row.TimelineTitle, StandingOutcome.from_payload(outcome), version_id)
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
    return replace(standing, history=tuple(history))


async def _published_standing(
    session: AsyncSession, title_id: int, version_id: int, at: datetime
) -> ReleaseStanding | None:
    publication_id = await session.scalar(
        select(TimelinePublication.id)
        .where(TimelinePublication.title_id == title_id, TimelinePublication.published_at <= Instant(at))
        .order_by(TimelinePublication.published_at.desc(), TimelinePublication.id.desc())
        .limit(1)
    )
    if publication_id is None:
        return await _legacy_publication(session, title_id, version_id, at)
    row = (
        await session.execute(
            select(TimelineTitle, TimelineOutcome.payload, TimelinePublication.published_at, TimelinePublication.run_id)
            .select_from(TimelinePublication)
            .join(TimelineTitle, TimelineTitle.id == TimelinePublication.title_id)
            .join(TimelinePublishedOutcome, TimelinePublishedOutcome.publication_id == TimelinePublication.id)
            .join(TimelineOutcome, TimelineOutcome.id == TimelinePublishedOutcome.outcome_id)
            .where(
                TimelinePublication.id == publication_id,
                TimelinePublishedOutcome.releases.contains(cast(literal(version_id), Integer)),
            )
        )
    ).one_or_none()
    if row is None:
        return None
    title, payload, published_at, run_id = row
    return await _describe_standing(
        session,
        replace(
            _standing(title, StandingOutcome.from_payload(payload), version_id),
            published_at=published_at.to_stdlib(),
            publication_baseline=run_id is None,
        ),
    )


async def _legacy_publication(
    session: AsyncSession, title_id: int, version_id: int, at: datetime
) -> ReleaseStanding | None:
    row = (
        await session.execute(
            select(TimelineTitle, RecordLedgerEntry, RecordDefinition)
            .select_from(TimelineTitle)
            .join(
                Record,
                (Record.version_id == version_id)
                & (Record.build_kind == TimelineTitle.build_kind)
                & (Record.category_key == TimelineTitle.category_key)
                & (Record.criterion == TimelineTitle.base_title),
            )
            .join(RecordLedgerEntry, RecordLedgerEntry.record_id == Record.id)
            .join(RecordDefinition, RecordDefinition.id == RecordLedgerEntry.definition_id)
            .where(TimelineTitle.id == title_id, RecordLedgerEntry.published_at <= Instant(at))
            .order_by(RecordLedgerEntry.published_at.desc(), RecordLedgerEntry.id.desc())
            .limit(1)
        )
    ).one_or_none()
    if row is None:
        return None
    title, entry, definition = row
    frontier = FRONTIER.validate_python(entry.frontier).standings if entry.frontier else None
    outcome = StandingOutcome(
        tuple(
            StandingHolder(type_cast(int, holder["build_id"]), type_cast(dict[str, object], holder["metric_snapshot"]))
            for holder in entry.holders
        ),
        gaps=frontier.gaps if frontier is not None else (),
        frontier=replace(frontier, gaps=()) if frontier is not None else None,
    )
    standing = await _describe_standing(session, _standing(title, outcome, version_id))
    published_at = entry.published_at.to_stdlib()
    return replace(
        standing,
        catalogue_name=definition.catalogue_name,
        published_at=published_at,
        retired_at=published_at if entry.retired else None,
    )


async def _retired_standing(session: AsyncSession, title_id: int, version_id: int) -> ReleaseStanding | None:
    previous = (
        select(TimelinePublication.id, TimelinePublication.published_at)
        .join(TimelinePublishedOutcome, TimelinePublishedOutcome.publication_id == TimelinePublication.id)
        .where(
            TimelinePublication.title_id == title_id,
            TimelinePublishedOutcome.releases.contains(cast(literal(version_id), Integer)),
        )
        .order_by(TimelinePublication.id.desc())
        .limit(1)
        .subquery()
    )
    row = (
        await session.execute(
            select(TimelineTitle, TimelinePublication.published_at, previous.c.published_at)
            .select_from(TimelinePublication)
            .join(TimelineTitle, TimelineTitle.id == TimelinePublication.title_id)
            .join(previous, TimelinePublication.id > previous.c.id)
            .where(TimelinePublication.title_id == title_id)
            .order_by(TimelinePublication.id)
            .limit(1)
        )
    ).one_or_none()
    if row is None:
        return None
    title, retired_at, last_seen_at = row
    return await _describe_standing(
        session,
        replace(
            _standing(title, StandingOutcome(), version_id),
            retired_at=retired_at.to_stdlib(),
            previous_publication_at=last_seen_at.to_stdlib(),
        ),
    )


async def _describe_standing(session: AsyncSession, standing: ReleaseStanding) -> ReleaseStanding:
    (standing,) = await _name_standings(session, (standing,))
    release = await session.get(Version, standing.version_id)
    return replace(standing, release=RecordRelease(release.id, *release.number)) if release is not None else standing


async def list_release_standings(
    session: AsyncSession,
    *,
    version_id: int,
    kind: BuildKind | None,
    criterion: RecordCriterion | None,
    selector: PageSelector,
    page_size: int,
    opening: DoorOpeningFilter = ANY_DOOR_OPENING,
) -> Page[ReleaseStanding]:
    query = _release_rows(version_id)
    if kind is not None:
        query = query.where(TimelineTitle.build_kind == kind)
    if criterion is not None:
        query = query.where(TimelineTitle.base_title == criterion)
    if not opening.is_any:
        category = TimelineTitle.category_key.expression
        size = door_opening(category)
        width, height, depth = (
            cast(func.nullif(func.split_part(size, "x", axis), ""), Integer()) for axis in (1, 2, 3)
        )
        query = query.where(
            *door_opening_conditions(
                opening, width, height, func.coalesce(depth, 1), flippable=category_opening_flippable(category)
            )
        )
    total = await session.scalar(select(func.count()).select_from(query.subquery())) or 0
    order = KeysetOrder(
        f"release-standings:{version_id}",
        category_order_key(TimelineTitle.category_key.expression),
        TimelineTitle.id,
        descending=False,
    )
    page = await order.page(session, query, selector, page_size=page_size, total=total)
    standings = tuple(
        _standing(title, StandingOutcome.from_payload(payload), version_id) for title, payload in page.items
    )
    return replace(page, items=await _name_standings(session, standings))


async def _name_standings(session: AsyncSession, standings: tuple[ReleaseStanding, ...]) -> tuple[ReleaseStanding, ...]:
    if not standings:
        return ()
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
        select(TimelineTitle.id, RecordDefinition)
        .join(RecordDefinition, RecordDefinition.id == definition_ids)
        .where(TimelineTitle.id.in_([standing.title_id for standing in standings]))
    )
    names = {title_id: definition for title_id, definition in rows}
    return tuple(
        replace(standing, catalogue_name=name.name_for_category(standing.category_key, standing.criterion))
        if (name := names.get(standing.title_id)) is not None
        else standing
        for standing in standings
    )


def _standing(title: TimelineTitle, outcome: StandingOutcome, version_id: int) -> ReleaseStanding:
    first = outcome.holders[0] if outcome.holders else None
    return ReleaseStanding(
        title.id,
        version_id,
        type_cast(Edition, title.edition),
        BuildKind(title.build_kind),
        title.category_key,
        RecordCriterion(title.base_title),
        outcome,
        metrics=holder_metrics(title.build_kind, first.measurement) if first is not None else {},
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
