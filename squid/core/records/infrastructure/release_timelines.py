"""Publish and query release-specific outcomes and dated holder periods."""

import hashlib
import json
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import replace
from datetime import datetime
from itertools import batched
from typing import cast as type_cast

from sqlalchemy import DateTime, Integer, Select, cast, delete, exists, func, insert, literal, or_, select
from sqlalchemy.dialects.postgresql import MultiRange, Range
from sqlalchemy.ext.asyncio import AsyncSession

from squid.core.pagination import Page, PageSelector
from squid.core.persistence.paging import KeysetOrder
from squid.core.records.application.computation.progress import record_rebuild_checkpoint
from squid.core.records.application.computation.release_history import ReleasePeriod
from squid.core.records.application.models import ReleaseStanding
from squid.core.records.domain import BuildKind, RecordCriterion
from squid.core.records.infrastructure.catalogue_order import category_order_key
from squid.core.records.timeline_models import TimelineCurrent, TimelineOutcome, TimelinePeriod, TimelineTitle
from squid.core.versions.domain import Edition
from squid.core.versions.models import Version


async def replace_release_timelines(session: AsyncSession, kind: BuildKind, periods: Sequence[ReleasePeriod]) -> None:
    """Replace a whole kind's projection inside its generation-checked publication transaction."""
    titles = await session.scalars(select(TimelineTitle).where(TimelineTitle.build_kind == kind))
    existing = {(title.edition, title.category_key, title.base_title): title for title in titles}
    grouped: dict[tuple[str, str, str], list[tuple[ReleasePeriod, bytes]]] = defaultdict(list)
    for period in periods:
        payload = json.dumps(period.outcome, sort_keys=True, separators=(",", ":"), allow_nan=False)
        digest = hashlib.sha256(payload.encode()).digest()
        grouped[period.edition, period.category_key, period.criterion.value].append((period, digest))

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
                build_kind=kind, edition=edition, category_key=category, base_title=criterion, fingerprint=fingerprint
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
    for chunk in batched((*replaced_ids, *(title.id for title in retired)), 1000, strict=False):
        for model in (TimelinePeriod, TimelineCurrent):
            removed = await session.scalars(delete(model).where(model.title_id.in_(chunk)).returning(model.outcome_id))
            orphan_candidates.update(removed)

    payloads = {digest: period.outcome for _, entries in changed for period, digest in entries}
    outcome_ids: dict[bytes, int] = {}
    for chunk in batched(payloads, 1000, strict=False):
        record_rebuild_checkpoint("publishing release outcomes")
        rows = await session.execute(
            select(TimelineOutcome.digest, TimelineOutcome.id).where(TimelineOutcome.digest.in_(chunk))
        )
        outcome_ids.update((digest, id_) for digest, id_ in rows)
        missing = [{"digest": digest, "payload": payloads[digest]} for digest in chunk if digest not in outcome_ids]
        if missing:
            rows = await session.execute(
                insert(TimelineOutcome).returning(TimelineOutcome.digest, TimelineOutcome.id), missing
            )
            outcome_ids.update((digest, id_) for digest, id_ in rows)

    current: list[dict[str, object]] = []
    history: list[dict[str, object]] = []
    for title, entries in changed:
        for period, digest in entries:
            values: dict[str, object] = {
                "title_id": title.id,
                "outcome_id": outcome_ids[digest],
                "releases": MultiRange(Range(start, stop) for start, stop in period.releases),
            }
            if period.current:
                current.append(values)
            else:
                history.append({**values, "held_during": Range(period.held_from, period.held_until)})
    record_rebuild_checkpoint("writing release timeline periods")
    if current:
        await session.execute(insert(TimelineCurrent), current)
    if history:
        await session.execute(insert(TimelinePeriod), history)

    for chunk in batched(orphan_candidates - set(outcome_ids.values()), 1000, strict=False):
        await session.execute(
            delete(TimelineOutcome).where(
                TimelineOutcome.id.in_(chunk),
                ~exists().where(TimelineCurrent.outcome_id == TimelineOutcome.id),
                ~exists().where(TimelinePeriod.outcome_id == TimelineOutcome.id),
            )
        )


async def release_outcome_at(
    session: AsyncSession,
    *,
    kind: BuildKind,
    category_key: str,
    criterion: RecordCriterion,
    version_id: int,
    at: datetime | None = None,
) -> dict[str, object] | None:
    """Return a release's current outcome, or its reconstructed outcome at a UTC instant."""
    query = _release_rows(version_id, at).where(
        TimelineTitle.build_kind == kind,
        TimelineTitle.category_key == category_key,
        TimelineTitle.base_title == criterion,
    )
    row = (await session.execute(query)).one_or_none()
    return row.payload if row is not None else None


async def release_standing(
    session: AsyncSession, *, title_id: int, version_id: int, at: datetime | None = None
) -> ReleaseStanding | None:
    row = (await session.execute(_release_rows(version_id, at).where(TimelineTitle.id == title_id))).one_or_none()
    return _standing(row.TimelineTitle, row.payload, version_id) if row is not None else None


async def list_release_standings(
    session: AsyncSession,
    *,
    version_id: int,
    kind: BuildKind | None,
    criterion: RecordCriterion | None,
    selector: PageSelector,
    page_size: int,
) -> Page[ReleaseStanding]:
    query = _release_rows(version_id)
    if kind is not None:
        query = query.where(TimelineTitle.build_kind == kind)
    if criterion is not None:
        query = query.where(TimelineTitle.base_title == criterion)
    total = await session.scalar(select(func.count()).select_from(query.subquery())) or 0
    order = KeysetOrder(
        f"release-standings:{version_id}",
        category_order_key(TimelineTitle.category_key.expression),
        TimelineTitle.id,
        descending=False,
    )
    page = await order.page(session, query, selector, page_size=page_size, total=total)
    return replace(page, items=tuple(_standing(title, outcome, version_id) for title, outcome in page.items))


def _standing(title: TimelineTitle, outcome: dict[str, object], version_id: int) -> ReleaseStanding:
    return ReleaseStanding(
        title.id,
        version_id,
        type_cast(Edition, title.edition),
        BuildKind(title.build_kind),
        title.category_key,
        RecordCriterion(title.base_title),
        outcome,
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
