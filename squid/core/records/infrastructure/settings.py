"""Rules revision activation and record release aliases."""

from collections.abc import Callable
from re import fullmatch

from sqlalchemy import exists, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from whenever import Instant

from squid.core.errors import NotFoundError, ValidationError
from squid.core.records.application.read_models import RecordReleaseAlias
from squid.core.records.domain import BuildKind, RecordVersionShortcut
from squid.core.records.domain.models import RecomputeTarget, RecordRelease
from squid.core.records.infrastructure.queue import PostgresRecordQueue
from squid.core.records.models import RecordVersionAlias, RulesRevision
from squid.core.versions.domain import Edition
from squid.core.versions.models import Version

RULES_SOURCE_DIGEST = "312af53ee50a0cb0cee37673a763a6072321039777451997acc23cb26a6ba9ac"

RANKING_VERSION = "15"

TITLE_FORMAT_VERSION = "7"

RECORD_KINDS = tuple(BuildKind)
"""The build kinds that have records."""


class PostgresRecordSettings:
    """The active rules revision and the release aliases records are published at."""

    def __init__(self, active_session: Callable[[], AsyncSession], queue: PostgresRecordQueue) -> None:
        self._active_session = active_session
        self._queue = queue

    async def active_rules_revision_id(self) -> int:
        """Return the active rules revision, activating it and queuing full recomputes when needed."""
        session = self._active_session()
        await session.execute(
            select(func.pg_advisory_xact_lock(func.hashtextextended("record-rules-revision-activation", 0)))
        )
        active_id = (
            await session.execute(
                select(RulesRevision.id)
                .where(RulesRevision.activated_at.is_not(None))
                .order_by(RulesRevision.activated_at.desc(), RulesRevision.id.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        rules_revision = (
            await session.execute(
                select(RulesRevision).where(
                    RulesRevision.rules_source_digest == RULES_SOURCE_DIGEST,
                    RulesRevision.ranking_version == RANKING_VERSION,
                    RulesRevision.title_format_version == TITLE_FORMAT_VERSION,
                )
            )
        ).scalar_one_or_none()
        if rules_revision is not None and rules_revision.id == active_id:
            return rules_revision.id

        now = Instant.now()
        if rules_revision is None:
            rules_revision = RulesRevision(
                rules_source_digest=RULES_SOURCE_DIGEST,
                ranking_version=RANKING_VERSION,
                title_format_version=TITLE_FORMAT_VERSION,
                activated_at=now,
            )
            session.add(rules_revision)
            await session.flush()
        else:
            rules_revision.activated_at = now
        await session.execute(
            update(RulesRevision)
            .where(RulesRevision.id != rules_revision.id, RulesRevision.activated_at.is_not(None))
            .values(activated_at=None)
        )
        for kind in RECORD_KINDS:
            await self._queue.enqueue(kind, RecomputeTarget.KIND, "rules_revision_activation")
        return rules_revision.id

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
                set_={"version_id": version_id},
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
            .values(version_id=releases.c.id)
            .returning(RecordVersionAlias.edition)
        )
        if changed.all():
            for kind in RECORD_KINDS:
                await self._queue.enqueue(kind, RecomputeTarget.KIND, "current_version_changed")
