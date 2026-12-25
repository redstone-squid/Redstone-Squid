"""PostgreSQL adapter for durable schematic jobs."""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from datetime import timedelta
from typing import Any, cast
from uuid import uuid4

from sqlalchemy import Select, delete, func, select, tuple_, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from squid.core.errors import RateLimitedError
from squid.core.pagination import Page, PageSelector
from squid.core.persistence.paging import KeysetOrder
from squid.core.persistence.queue import ClaimedRowQueue, QueueSpec
from squid.core.persistence.types import database_now
from squid.core.schematics.application.jobs import (
    RENDER_OPERATIONS,
    ClaimedSchematicJob,
    SchematicCleanupClaim,
    SchematicJobErrorKind,
    SchematicJobOperation,
    SchematicJobSnapshot,
    VideoListFilters,
)
from squid.core.schematics.models import BuildSchematic, SchematicJob

SCHEMATIC_JOB_SPEC = QueueSpec(
    name="schematic_jobs",
    model=SchematicJob,
    key=(SchematicJob.id,),
    available_at=SchematicJob.available_at,
    claimed_at=SchematicJob.claimed_at,
    claim_token=SchematicJob.claim_token,
    attempts=SchematicJob.attempts,
    last_error=SchematicJob.last_error,
    dead_at=SchematicJob.dead_at,
    # Keep completed rows for result polling, but exclude them from new work claims.
    pending=SchematicJob.completed_at.is_(None),
)


class PostgresSchematicJobRepository:
    """Persist native-engine job leases, outcomes, and retained outputs.

    The caller owns the transaction. Updates from workers apply only while their claim token
    matches; completed rows remain available for client polling until retention expires.
    """

    def __init__(self, active_session: Callable[[], AsyncSession]) -> None:
        self._active_session = active_session
        self._queue = ClaimedRowQueue(SCHEMATIC_JOB_SPEC)

    async def submit(
        self,
        operation: SchematicJobOperation,
        params: Mapping[str, Any],
        input_keys: Sequence[str],
    ) -> int:
        session = self._active_session()
        owner = params.get("video", {}).get("account_id") if operation == "render_video" else None
        if owner is not None:
            # Serialize account admission so simultaneous requests cannot exceed the queue budget.
            await session.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(f"video:{owner}", 0))))
            active = await session.scalar(
                select(func.count())
                .select_from(SchematicJob)
                .where(
                    SchematicJob.operation == "render_video",
                    SchematicJob.params["video"]["account_id"].astext == str(owner),
                    SchematicJob.completed_at.is_(None),
                    SchematicJob.dead_at.is_(None),
                )
            )
            if active is not None and active >= 2:
                raise RateLimitedError(retry_after=30)
        statement = (
            insert(SchematicJob)
            .values(operation=operation, params=dict(params), input_keys=list(input_keys), error_context={})
            .returning(SchematicJob.id)
        )
        session = self._active_session()
        job_id = await session.scalar(statement)
        assert job_id is not None
        return job_id

    async def get(self, job_id: int) -> SchematicJobSnapshot | None:
        row = await self._active_session().get(SchematicJob, job_id)
        return None if row is None else _schematic_job_snapshot(row)

    async def list_videos(
        self, account_id: int, *, filters: VideoListFilters, selector: PageSelector, page_size: int
    ) -> Page[SchematicJobSnapshot]:
        session = self._active_session()
        order = KeysetOrder("newest", SchematicJob.id, SchematicJob.id, descending=True)
        total = await session.scalar(
            _videos(select(func.count()).select_from(SchematicJob), account_id, filters.schematic_ids)
        )
        page = await order.page(
            session,
            _videos(select(SchematicJob), account_id, filters.schematic_ids),
            selector,
            page_size=page_size,
            total=total or 0,
        )
        return replace(page, items=tuple(_schematic_job_snapshot(row) for row in page.items))

    async def claim(self, *, limit: int, renders: bool | None = None) -> Sequence[ClaimedSchematicJob]:
        is_render = SchematicJob.operation.in_(RENDER_OPERATIONS)
        where = () if renders is None else (is_render if renders else ~is_render,)
        return tuple(
            ClaimedSchematicJob(
                id=row.id,
                operation=cast(SchematicJobOperation, row.operation),
                params=cast(Mapping[str, Any], row.params),
                input_keys=tuple(row.input_keys),
                attempts=row.attempts,
                claim_token=self._queue.token_of(row),
            )
            for row in await self._queue.claim(limit=limit, where=where, session=self._active_session())
        )

    async def renew(self, job: ClaimedSchematicJob) -> bool:
        statement = (
            update(SchematicJob)
            .where(
                SchematicJob.id == job.id,
                self._queue.held_by(job.claim_token),
                SchematicJob.completed_at.is_(None),
                SchematicJob.dead_at.is_(None),
            )
            .values(claimed_at=database_now())
            .returning(SchematicJob.id)
        )
        return await self._active_session().scalar(statement) is not None

    async def register_result_object(self, job: ClaimedSchematicJob, object_key: str) -> bool:
        statement = (
            update(SchematicJob)
            .where(SchematicJob.id == job.id, self._queue.held_by(job.claim_token))
            .values(
                result_object_keys=func.array_append(
                    func.array_remove(SchematicJob.result_object_keys, object_key), object_key
                )
            )
            .returning(SchematicJob.id)
        )
        session = self._active_session()
        return await session.scalar(statement) is not None

    async def complete(
        self,
        job: ClaimedSchematicJob,
        result: Mapping[str, Any],
        result_object_key: str | None,
        *,
        retention_hours: int,
    ) -> bool:
        # This queue answers client polls from the row, so acknowledging it means
        # writing the terminal state rather than deleting the work.
        outcome = await self._queue.complete(
            (SchematicJob.id == job.id,),
            job.claim_token,
            session=self._active_session(),
            values={
                "result": dict(result),
                "result_object_key": result_object_key,
                "completed_at": func.now(),
                "expires_at": func.now() + timedelta(hours=retention_hours),
                "last_error": None,
                "error_kind": None,
                "error_context": {},
            },
        )
        return outcome.applied

    async def fail(
        self,
        job: ClaimedSchematicJob,
        error: str,
        *,
        error_kind: SchematicJobErrorKind,
        error_context: Mapping[str, Any],
        max_attempts: int,
        terminal: bool,
        retention_hours: int,
    ) -> bool:
        diagnostics: dict[str, Any] = {"error_kind": error_kind, "error_context": dict(error_context)}
        outcome = await self._queue.fail(
            (SchematicJob.id == job.id,),
            job.claim_token,
            session=self._active_session(),
            attempts=job.attempts,
            error=error,
            max_attempts=max_attempts,
            terminal=terminal,
            values=diagnostics,
            dead_values={**diagnostics, "expires_at": func.now() + timedelta(hours=retention_hours)},
        )
        return outcome.dead_lettered

    async def claim_cleanup(self, *, limit: int) -> tuple[SchematicCleanupClaim, ...]:
        """Reserve expired jobs and collect their output keys for deletion outside the transaction.

        Input keys are shared content-addressed objects and are not owned by an individual job.
        """
        session = self._active_session()
        jobs = (
            await session.scalars(
                select(SchematicJob)
                .where(SchematicJob.expires_at <= func.now(), self._queue.reclaimable())
                .order_by(SchematicJob.expires_at, SchematicJob.id)
                .limit(limit)
                .with_for_update(skip_locked=True)
            )
        ).all()
        claims = []
        for job in jobs:
            token = uuid4()
            job.claim_token = token
            job.claimed_at = database_now()
            keys = tuple(
                dict.fromkeys(key for key in (*job.result_object_keys, job.result_object_key) if key is not None)
            )
            claims.append(SchematicCleanupClaim(job.id, token, keys))
        return tuple(claims)

    async def complete_cleanup(self, jobs: Sequence[SchematicCleanupClaim]) -> int:
        claims = [(job.id, job.claim_token) for job in jobs]
        removed = await self._active_session().scalars(
            delete(SchematicJob)
            .where(tuple_(SchematicJob.id, SchematicJob.claim_token).in_(claims), SchematicJob.expires_at <= func.now())
            .returning(SchematicJob.id)
        )
        return len(removed.all())

    async def release_cleanup(self, jobs: Sequence[SchematicCleanupClaim]) -> None:
        claims = [(job.id, job.claim_token) for job in jobs]
        await self._active_session().execute(
            update(SchematicJob)
            .where(tuple_(SchematicJob.id, SchematicJob.claim_token).in_(claims))
            .values(claim_token=None, claimed_at=None)
        )


def _schematic_job_snapshot(row: SchematicJob) -> SchematicJobSnapshot:
    return SchematicJobSnapshot(
        id=row.id,
        completed_at=row.completed_at,
        dead_at=row.dead_at,
        result=cast(Mapping[str, Any] | None, row.result),
        result_object_key=row.result_object_key,
        last_error=row.last_error,
        error_kind=cast(SchematicJobErrorKind | None, row.error_kind),
        error_context=cast(Mapping[str, Any], row.error_context),
        operation=row.operation,
        params=row.params,
        claimed_at=row.claimed_at,
        expires_at=row.expires_at,
    )


def _videos[S: Select[Any]](statement: S, account_id: int, schematic_ids: tuple[int, ...]) -> S:
    """Keep the account's video jobs whose attachment still holds the file they rendered."""
    video = SchematicJob.params["video"]
    statement = statement.join(
        BuildSchematic,
        (BuildSchematic.id == video["schematic_id"].as_integer())
        & (BuildSchematic.file_sha256 == video["source_sha256"].as_string()),
    ).where(SchematicJob.operation == "render_video", video["account_id"].as_integer() == account_id)
    if schematic_ids:
        statement = statement.where(BuildSchematic.id.in_(schematic_ids))
    return statement
