"""Claim-fenced persistence for inference inputs and stable candidates."""

from collections.abc import Callable
from dataclasses import replace
from typing import override
from uuid import UUID, uuid4

from pydantic import TypeAdapter
from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from whenever import Instant

from squid.core.builds.application.inference import InferredSpec
from squid.core.builds.models import Build
from squid.core.errors import AuthorizationError, ConflictError, JSONValue
from squid.core.pagination import Page, PageSelector
from squid.core.persistence.advisory_locks import AdvisoryLockNamespace, lock_key
from squid.core.persistence.paging import KeysetOrder
from squid.core.submissions.application.inference_runs import (
    RUN_RETENTION_DAYS,
    InferenceCandidate,
    InferenceClaim,
    InferenceRunRepository,
    InferenceStatus,
    RetainedCandidates,
    RunListing,
    candidate_id,
    inference_busy,
)
from squid.core.submissions.errors import DraftCapacityExceededError
from squid.core.submissions.infrastructure.inference_codec import INFERENCE_BUNDLE, SOURCE_FILES
from squid.core.submissions.models.entities import SubmissionDraft
from squid.core.submissions.models.inference import SubmissionInferenceRun

_CANDIDATE = TypeAdapter(InferredSpec)


class PostgresInferenceRunRepository(InferenceRunRepository):
    """Store inference inputs and candidates in the caller's transaction.

    Admission is serialized across all runs. Submission runs share a global
    capacity limit; recalculation runs do not count toward it. Claims last five
    minutes and completion checks both the token and its expiry.
    """

    def __init__(self, active_session: Callable[[], AsyncSession]) -> None:
        self._active_session = active_session

    @override
    async def begin(self, run_id: UUID, owner: int, inputs: dict[str, JSONValue], *, capacity: int) -> InferenceClaim:
        session = self._active_session()
        await lock_key(session, "inference-runs", namespace=AdvisoryLockNamespace.SUBMISSION_DRAFT_CAPACITY)
        now = await session.scalar(select(func.clock_timestamp()))
        assert now is not None
        current = Instant(now)
        row = await session.get(SubmissionInferenceRun, run_id, with_for_update=True)
        if row is not None:
            # A run ID identifies exact inputs, so a retry cannot replace the prompt.
            if row.owner_account_id != owner:
                raise AuthorizationError
            if row.expires_at is not None and row.expires_at <= current:
                message = "This inference run has expired."
                raise ConflictError(message)
            if row.inputs != inputs:
                message = "An inference run cannot be reused with different inputs."
                raise ConflictError(message)
            if row.state == "completed":
                return InferenceClaim(None, _candidates(row))
            if row.claim_expires_at is not None and row.claim_expires_at > current:
                raise inference_busy()
        else:
            terminal = (
                select(func.count())
                .select_from(SubmissionDraft)
                .where(
                    SubmissionDraft.inference_run_id == SubmissionInferenceRun.id,
                    SubmissionDraft.status.in_(("submitted", "expired")),
                )
                .correlate(SubmissionInferenceRun)
                .scalar_subquery()
            )
            count = await session.scalar(
                select(func.count())
                .select_from(SubmissionInferenceRun)
                .where(
                    SubmissionInferenceRun.unexpired(func.now()),
                    SubmissionInferenceRun.inputs["purpose"].astext.is_distinct_from("recalculation"),
                    or_(
                        SubmissionInferenceRun.state != "completed",
                        func.jsonb_array_length(SubmissionInferenceRun.candidates) > terminal,
                    ),
                )
            )
            if inputs.get("purpose") != "recalculation" and (count or 0) >= capacity:
                raise DraftCapacityExceededError(capacity)
            row = SubmissionInferenceRun(
                id=run_id,
                owner_account_id=owner,
                inputs=inputs,
                state="processing",
                expires_at=current.add(days=RUN_RETENTION_DAYS, days_assumed_24h_ok=True),
                claim_token=None,
                claim_expires_at=None,
            )
            session.add(row)
        row.state = "processing"
        row.claim_token = uuid4()
        row.claim_expires_at = current.add(minutes=5)
        return InferenceClaim(row.claim_token)

    @override
    async def complete(
        self, run_id: UUID, token: UUID, inferred: tuple[InferredSpec, ...]
    ) -> tuple[InferenceCandidate, ...]:
        session = self._active_session()
        row = await self._claim(session, run_id, token)
        if row is None:
            raise inference_busy()
        row.candidates = [_CANDIDATE.dump_python(candidate, mode="json") for candidate in inferred]
        row.state = "completed"
        if row.inputs.get("purpose") == "submission" and any(candidate.spec.category is None for candidate in inferred):
            # Staff must choose a build kind before the candidate can become a draft, so keep it until they have.
            row.expires_at = None
        row.claim_token = None
        row.claim_expires_at = None
        return _candidates(row)

    @override
    async def fail(self, run_id: UUID, token: UUID) -> None:
        session = self._active_session()
        row = await self._claim(session, run_id, token)
        if row is not None:
            row.state = "failed"
            row.claim_token = None
            row.claim_expires_at = None

    @override
    async def retained(
        self, run_id: UUID
    ) -> tuple[int, dict[str, JSONValue], bool, tuple[InferenceCandidate, ...]] | None:
        session = self._active_session()
        row = await session.scalar(
            select(SubmissionInferenceRun).where(
                SubmissionInferenceRun.id == run_id, SubmissionInferenceRun.unexpired(func.now())
            )
        )
        return (
            (row.owner_account_id, row.inputs, row.state == "completed", _candidates(row)) if row is not None else None
        )

    @override
    async def get(self, run_id: UUID) -> RetainedCandidates | None:
        session = self._active_session()
        row = await session.scalar(
            select(SubmissionInferenceRun).where(
                SubmissionInferenceRun.id == run_id,
                SubmissionInferenceRun.unexpired(func.now()),
                SubmissionInferenceRun.inputs["purpose"].astext == "submission",
            )
        )
        if row is None:
            return None
        return RetainedCandidates(
            row.owner_account_id,
            _candidates(row),
            awaiting_review=row.expires_at is None,
            completed=row.state == "completed",
        )

    @override
    async def public_status(self, run_id: UUID) -> InferenceStatus | None:
        session = self._active_session()
        row = await session.get(SubmissionInferenceRun, run_id)
        if (
            row is None
            or row.inputs.get("purpose") != "submission"
            or (row.expires_at is not None and row.expires_at <= Instant.now())
        ):
            return None
        bundle = INFERENCE_BUNDLE.validate_python(row.inputs["bundle"])
        drafts = {
            item.id: item
            for item in await session.scalars(select(SubmissionDraft).where(SubmissionDraft.inference_run_id == run_id))
        }
        saved = {
            draft_id: build_id
            for draft_id, build_id in await session.execute(
                select(Build.source_submission_draft_id, Build.id).where(Build.source_submission_draft_id.in_(drafts))
            )
        }
        states = tuple(
            f"saved as build #{saved[candidate.id]}"
            if candidate.id in saved
            else drafts[candidate.id].status.value.replace("_", " ")
            if candidate.id in drafts
            else "needs category"
            if candidate.spec.category is None
            else "awaiting draft admission"
            for candidate in _candidates(row)
        )
        return InferenceStatus(bundle.channel_id, bundle.server_id, bundle.primary[0].message_id, row.state, states)

    @override
    async def list_active(self, *, owner: int | None, selector: PageSelector, page_size: int) -> Page[RunListing]:
        session = self._active_session()
        run = SubmissionInferenceRun
        bundle = run.inputs["bundle"]
        query = select(
            run.id,
            run.state,
            bundle["server_id"].astext,
            bundle["channel_id"].astext,
            bundle["primary"][0]["message_id"].astext,
        ).where(run.inputs["purpose"].astext == "submission")
        if owner is None:
            query = query.where(run.expires_at.is_(None))
            order = KeysetOrder("inference_review", run.id, run.id, descending=False)
        else:
            query = query.where(run.owner_account_id == owner, run.unexpired(func.now()))
            order = KeysetOrder("inference_active", run.expires_at, run.id, descending=True, nulls_first=True)
        total = await session.scalar(select(func.count()).select_from(query.subquery()))
        page = await order.page(session, query, selector, page_size=page_size, total=total or 0)
        return replace(
            page,
            items=tuple(
                RunListing(
                    run_id,
                    completed=state == "completed",
                    source_url=f"https://discord.com/channels/{guild}/{channel}/{message}" if guild else None,
                )
                for run_id, state, guild, channel, message in page.items
            ),
        )

    @override
    async def finish_review(self, run_id: UUID, *, expires_at: Instant) -> None:
        session = self._active_session()
        await session.execute(
            update(SubmissionInferenceRun)
            .where(SubmissionInferenceRun.id == run_id, SubmissionInferenceRun.expires_at.is_(None))
            .values(expires_at=expires_at)
        )

    @override
    async def expired(self) -> tuple[tuple[UUID, int], ...]:
        session = self._active_session()
        rows = await session.scalars(
            select(SubmissionInferenceRun)
            .where(SubmissionInferenceRun.expires_at <= func.now())
            .order_by(SubmissionInferenceRun.expires_at)
            .limit(100)
        )
        result: list[tuple[UUID, int]] = []
        for row in rows:
            images = row.inputs.get("images", [])
            assert isinstance(images, list)
            result.append((row.id, len(images)))
        return tuple(result)

    @override
    async def delete_expired(self, run_id: UUID) -> None:
        session = self._active_session()
        await session.execute(
            delete(SubmissionInferenceRun).where(
                SubmissionInferenceRun.id == run_id, SubmissionInferenceRun.expires_at <= func.now()
            )
        )

    async def _claim(self, session: AsyncSession, run_id: UUID, token: UUID) -> SubmissionInferenceRun | None:
        return await session.scalar(
            select(SubmissionInferenceRun)
            .where(
                SubmissionInferenceRun.id == run_id,
                SubmissionInferenceRun.claim_token == token,
                SubmissionInferenceRun.claim_expires_at > func.clock_timestamp(),
                SubmissionInferenceRun.unexpired(func.clock_timestamp()),
            )
            .with_for_update()
        )


def _candidates(row: SubmissionInferenceRun) -> tuple[InferenceCandidate, ...]:
    inferred = tuple(_CANDIDATE.validate_python(value) for value in row.candidates)
    files = SOURCE_FILES.validate_python(row.inputs.get("source_files", []))
    message_owners: dict[int, set[int]] = {}
    for index, candidate in enumerate(inferred):
        for message in candidate.source_messages:
            message_owners.setdefault(message.id, set()).add(index)
    # Legacy files and messages without a candidate remain shared evidence for review.
    return tuple(
        InferenceCandidate(
            candidate_id(row.id, index),
            row.id,
            row.owner_account_id,
            candidate.spec,
            candidate.source_messages,
            tuple(
                source
                for source in files
                if source.source_message_id is None
                or not (owners := message_owners.get(source.source_message_id))
                or index in owners
            ),
        )
        for index, candidate in enumerate(inferred)
    )
