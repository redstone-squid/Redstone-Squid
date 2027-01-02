"""Rules revision activation and record release aliases."""

from collections.abc import Callable, Mapping
from re import fullmatch

from sqlalchemy import exists, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from whenever import Instant

from squid.core.builds.domain.models import BuildKind
from squid.core.errors import NotFoundError, ValidationError
from squid.core.events.infrastructure.repository import publish_domain_event
from squid.core.records.application.read_models import RecordReleaseAlias
from squid.core.records.domain import RecordVersionShortcut
from squid.core.records.domain.events import RecordAliasChanged
from squid.core.records.domain.models import RECORD_KINDS, RecomputeTarget, RecordRelease
from squid.core.records.infrastructure.queue import PostgresRecordQueue
from squid.core.records.models import (
    RecordInputGeneration,
    RecordRecomputeQueueItem,
    RecordVersionAlias,
    RulesRevision,
)
from squid.core.records.timeline_models import TimelineCurrent, TimelineOutcome, in_scope
from squid.core.tags.official import OFFICIAL_TAGS
from squid.core.versions.domain import Edition
from squid.core.versions.models import Version

RULES_SOURCE_DIGEST = "312af53ee50a0cb0cee37673a763a6072321039777451997acc23cb26a6ba9ac"

RANKING_VERSION = "20"
"""Bump to recompute every kind, when ranking code that they share changes."""

KIND_RANKING_VERSIONS: Mapping[BuildKind, str] = {
    BuildKind.DOOR: "2",
    BuildKind.EXTENDER: "1",
    BuildKind.FLYING_MACHINE: "1",
}
"""Add or bump a kind's version to recompute only that kind."""

TITLE_FORMAT_VERSION = "9"


def _ranking_version(kind: BuildKind) -> str:
    own = KIND_RANKING_VERSIONS.get(kind)
    return RANKING_VERSION if own is None else f"{RANKING_VERSION}.{own}"


_TAGS_DIGESTS = {kind: OFFICIAL_TAGS.record_digest(kind) for kind in RECORD_KINDS}
"""Kept apart from the rules revision, since each revision keeps its own copy of every record title."""


class PostgresRecordSettings:
    """Each kind's active rules revision and the release aliases records are published at."""

    def __init__(self, active_session: Callable[[], AsyncSession], queue: PostgresRecordQueue) -> None:
        self._active_session = active_session
        self._queue = queue

    async def activate_rules(self) -> None:
        """Activate every kind's rules and official tags, queuing a full recompute of each kind where either changed."""
        active = await self._active_rules()
        for kind in RECORD_KINDS:
            if kind not in active:
                await self.active_rules_revision_id(kind)

    async def active_rules_revision_id(self, kind: BuildKind) -> int:
        """Return the kind's rules revision, activating it and queuing a full recompute if its rules or tags changed."""
        if (active := (await self._active_rules()).get(kind)) is not None:
            return active
        # Publications hold this lock until they commit, so take it only to activate. Whoever
        # publishes under the returned revision checks again that it is active.
        session = self._active_session()
        await session.execute(
            select(func.pg_advisory_xact_lock(func.hashtextextended("record-rules-revision-activation", 0)))
        )
        if (active := (await self._active_rules()).get(kind)) is not None:
            return active
        version = _ranking_version(kind)
        revision_id = await session.scalar(
            select(RulesRevision.id).where(
                RulesRevision.rules_source_digest == RULES_SOURCE_DIGEST,
                RulesRevision.ranking_version == version,
                RulesRevision.title_format_version == TITLE_FORMAT_VERSION,
            )
        )
        if revision_id is None:
            rules_revision = RulesRevision(
                rules_source_digest=RULES_SOURCE_DIGEST,
                ranking_version=version,
                title_format_version=TITLE_FORMAT_VERSION,
            )
            session.add(rules_revision)
            await session.flush()
            revision_id = rules_revision.id
        await session.execute(
            update(RecordInputGeneration)
            .where(RecordInputGeneration.build_kind == kind)
            .values(rules_revision_id=revision_id, tags_digest=_TAGS_DIGESTS[kind])
        )
        await self._queue.enqueue(kind, RecomputeTarget.KIND, "rules_revision_activation")
        return revision_id

    async def _active_rules(self) -> dict[BuildKind, int]:
        """Return the active revision of each kind whose rules and official tags match this release."""
        rows = await self._active_session().execute(
            select(
                RecordInputGeneration.build_kind,
                RulesRevision.id,
                RulesRevision.ranking_version,
                RecordInputGeneration.tags_digest,
            )
            .join(RulesRevision, RulesRevision.id == RecordInputGeneration.rules_revision_id)
            .where(
                RulesRevision.rules_source_digest == RULES_SOURCE_DIGEST,
                RulesRevision.title_format_version == TITLE_FORMAT_VERSION,
            )
        )
        return {
            kind: id_
            for kind, id_, version, tags in rows
            if version == _ranking_version(kind) and tags == _TAGS_DIGESTS[kind]
        }

    async def set_version_alias(self, edition: Edition, name: str, version_id: int) -> RecordReleaseAlias:
        """Assign a custom alias and queue publication if its target changed."""
        if fullmatch(r"[a-z][a-z0-9_-]{0,63}", name) is None or name in {"all_time", "up_to_date"}:
            raise ValidationError(context={"reason": "invalid_record_alias", "alias": name})
        session = self._active_session()
        release = await session.scalar(
            select(Version)
            .where(Version.id == version_id, Version.edition == edition)
            .with_for_update(read=True, key_share=True)
        )
        if release is None:
            raise NotFoundError(context={"version_id": version_id, "edition": edition})
        statement = insert(RecordVersionAlias).values(edition=edition, name=name, version_id=version_id)
        changed = await session.scalar(
            statement.on_conflict_do_update(
                index_elements=[RecordVersionAlias.edition, RecordVersionAlias.name],
                set_={
                    "version_id": version_id,
                    "previous_version_id": func.coalesce(
                        RecordVersionAlias.previous_version_id, RecordVersionAlias.version_id
                    ),
                },
                where=RecordVersionAlias.version_id.is_distinct_from(version_id),
            ).returning(RecordVersionAlias.version_id)
        )
        if changed is not None:
            for kind in RECORD_KINDS:
                await self._queue.enqueue(kind, RecomputeTarget.KIND, "record_version_alias_changed")
        return RecordReleaseAlias(name, RecordRelease.from_version(release.id, release.release))

    async def active_current_version_id(self, edition: Edition = "Java") -> int | None:
        return await self._active_session().scalar(
            select(RecordVersionAlias.version_id).where(
                RecordVersionAlias.edition == edition, RecordVersionAlias.name == RecordVersionShortcut.UP_TO_DATE
            )
        )

    async def refresh_current_version(self) -> None:
        """Point each edition's up-to-date alias at its newest catalogued release."""
        session = self._active_session()
        await self._finish_transitions(session)
        releases = (
            select(Version.id, Version.edition)
            .distinct(Version.edition)
            .order_by(Version.edition, Version.sort_order.desc())
            .subquery()
        )
        outdated = (
            RecordVersionAlias.name == "up_to_date",
            RecordVersionAlias.edition == releases.c.edition,
            RecordVersionAlias.version_id.is_distinct_from(releases.c.id),
        )
        # Statement triggers fire even when an update matches no rows, and here they would
        # discard every cached listing each time the worker polls.
        if not await session.scalar(select(exists().where(*outdated))):
            return
        changed = await session.scalars(
            update(RecordVersionAlias)
            .where(*outdated)
            .values(
                version_id=releases.c.id,
                previous_version_id=func.coalesce(
                    RecordVersionAlias.previous_version_id, RecordVersionAlias.version_id
                ),
            )
            .returning(RecordVersionAlias.edition)
        )
        if changed.all():
            for kind in RECORD_KINDS:
                await self._queue.enqueue(kind, RecomputeTarget.KIND, "current_version_changed")

    @staticmethod
    async def _finish_transitions(session: AsyncSession) -> None:
        # Keep the original target through rapid changes and wait for every kind, including
        # claimed batches. Locking the alias gives concurrent maintenance workers one publisher.
        pending = await session.scalars(
            select(RecordVersionAlias)
            .where(RecordVersionAlias.previous_version_id.is_not(None))
            .with_for_update(skip_locked=True)
        )
        for alias in pending:
            if await session.scalar(select(exists().where(RecordRecomputeQueueItem.target == RecomputeTarget.KIND))):
                return
            old, new = alias.previous_version_id, alias.version_id
            assert old is not None and new is not None
            alias.previous_version_id = None
            alias.ready_at = Instant.now()
            if old == new:
                continue
            before, after = in_scope(TimelineCurrent, old), in_scope(TimelineCurrent, new)
            # Ignore gaps and history metadata. A missing result on either side also counts.
            result = func.jsonb_build_array(*(TimelineOutcome.payload[key] for key in ("holders", "ties", "points")))
            changed = await session.scalars(
                select(TimelineCurrent.record_id)
                .join(TimelineOutcome, TimelineOutcome.id == TimelineCurrent.outcome_id)
                .where(or_(before, after))
                .group_by(TimelineCurrent.record_id)
                .having(func.jsonb_agg(result).filter(before).is_distinct_from(func.jsonb_agg(result).filter(after)))
                .order_by(TimelineCurrent.record_id)
            )
            ids = list(changed)
            if ids:
                rows = await session.execute(select(Version.id, Version.label).where(Version.id.in_((old, new))))
                labels = {id_: label for id_, label in rows}
                await publish_domain_event(
                    session, RecordAliasChanged(new, alias.name, labels.get(old, str(old)), labels[new], ids)
                )
