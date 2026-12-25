"""PostgreSQL storage for recalculation proposals and their approval receipts.

Rows live in `submission_revision_proposals`, the table's name from before the rename.
"""

from collections.abc import Callable
from dataclasses import asdict, replace
from typing import Any
from uuid import UUID

from sqlalchemy import Select, and_, case, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from whenever import Instant

from squid.core.builds.domain import BuildSpec
from squid.core.builds.models import BuildSourceMessage
from squid.core.errors import AuthorizationError, ConflictError, NotFoundError
from squid.core.messages.domain import MessageRef
from squid.core.messages.models import Message
from squid.core.pagination import Page, PageSelector
from squid.core.persistence.advisory_locks import AdvisoryLockNamespace, lock_uuid
from squid.core.persistence.paging import KeysetOrder
from squid.core.submissions.application.recalculation_values import (
    CorrectionSource,
    RecalculationProposal,
    RecalculationProposalFilters,
    RecalculationProposalSort,
    RecalculationProposalStatus,
)
from squid.core.submissions.models.recalculation import SubmissionRecalculationProposal


class PostgresRecalculationProposals:
    """Store proposal snapshots and approval receipts in the caller's transaction.

    The application service saves the build in that same transaction. Repository
    methods neither authorize the actor nor commit on their own.
    """

    def __init__(self, active_session: Callable[[], AsyncSession]) -> None:
        self._active_session = active_session

    async def sources(self, message_ids: set[int]) -> dict[int, CorrectionSource]:
        session = self._active_session()
        links = await session.execute(
            select(BuildSourceMessage.message_id, BuildSourceMessage.build_id)
            .where(BuildSourceMessage.message_id.in_(message_ids))
            .order_by(BuildSourceMessage.build_id)
        )
        builds: dict[int, list[int]] = {}
        for message_id, build_id in links:
            builds.setdefault(message_id, []).append(build_id)
        messages = await session.scalars(select(Message).where(Message.id.in_(message_ids)))
        return {
            m.id: CorrectionSource(
                None if m.is_deleted else m.content,
                MessageRef(m.id, m.channel_id, m.guild_id).link if m.guild_id else None,
                tuple(builds.get(m.id, ())),
            )
            for m in messages
        }

    async def create(self, proposal: RecalculationProposal) -> RecalculationProposal:
        session = self._active_session()
        await lock_uuid(session, proposal.id, namespace=AdvisoryLockNamespace.SUBMISSION_RECALCULATION_PROPOSAL)
        existing = await session.get(SubmissionRecalculationProposal, proposal.id)
        if existing is not None:
            if existing.run_id != proposal.run_id or existing.owner_account_id != proposal.owner_account_id:
                raise AuthorizationError
            return _recalculation_proposal(existing)
        values = asdict(proposal)
        values["spec"] = proposal.spec.to_json()
        model = SubmissionRecalculationProposal(**values)
        session.add(model)
        return _recalculation_proposal(model)

    async def get(self, proposal_id: UUID) -> RecalculationProposal | None:
        session = self._active_session()
        model = await session.get(SubmissionRecalculationProposal, proposal_id)
        return _recalculation_proposal(model) if model is not None else None

    async def list_for_source(self, source_message_id: int) -> tuple[RecalculationProposal, ...]:
        session = self._active_session()
        rows = await session.scalars(
            select(SubmissionRecalculationProposal)
            .where(
                SubmissionRecalculationProposal.source_message_id == source_message_id,
            )
            .order_by(SubmissionRecalculationProposal.created_at.desc(), SubmissionRecalculationProposal.id)
        )
        return tuple(_recalculation_proposal(row) for row in rows)

    async def list_page(
        self,
        filters: RecalculationProposalFilters,
        *,
        sort: RecalculationProposalSort,
        selector: PageSelector,
        page_size: int,
        now: Instant,
    ) -> Page[RecalculationProposal]:
        session = self._active_session()
        proposal = SubmissionRecalculationProposal
        order = (
            KeysetOrder(sort, proposal.id, proposal.id, descending=True)
            if sort is RecalculationProposalSort.ID
            else KeysetOrder(sort, proposal.created_at, proposal.id, descending=False)
        )
        if sort is RecalculationProposalSort.DECIDED:
            key = case(
                (proposal.applied_revision.is_(None), proposal.expires_at),
                else_=func.coalesce(proposal.applied_at, proposal.created_at),
            )
            order = KeysetOrder(sort, key, proposal.id, descending=True)
        total = await session.scalar(_filtered(select(func.count()).select_from(proposal), filters, now))
        page = await order.page(
            session, _filtered(select(proposal), filters, now), selector, page_size=page_size, total=total or 0
        )
        return replace(page, items=tuple(_recalculation_proposal(row) for row in page.items))

    async def match(self, proposal: RecalculationProposal) -> RecalculationProposal:
        session = self._active_session()
        model = await session.scalar(
            select(SubmissionRecalculationProposal)
            .where(SubmissionRecalculationProposal.id == proposal.id)
            .with_for_update()
        )
        if model is None:
            raise NotFoundError
        if model.build_id is not None:
            if (model.build_id, model.expected_revision) != (proposal.build_id, proposal.expected_revision):
                message = "This candidate already has a retained review; renew it to change the target or revision."
                raise ConflictError(message)
            return _recalculation_proposal(model)
        model.build_id, model.expected_revision = proposal.build_id, proposal.expected_revision
        model.before, model.after = proposal.before, proposal.after
        return _recalculation_proposal(model)

    async def get_for_update(self, proposal_id: UUID) -> RecalculationProposal | None:
        model = await self._active_session().scalar(
            select(SubmissionRecalculationProposal)
            .where(SubmissionRecalculationProposal.id == proposal_id)
            .with_for_update()
        )
        return _recalculation_proposal(model) if model is not None else None

    async def mark_approved(self, proposal_id: UUID, *, account_id: int, revision: int) -> RecalculationProposal:
        session = self._active_session()
        model = await session.get(SubmissionRecalculationProposal, proposal_id)
        if model is None:
            raise NotFoundError
        model.approved_by_account_id = account_id
        model.applied_revision = revision
        model.applied_at = Instant.now().round("microsecond", mode="floor")
        await session.flush()
        return _recalculation_proposal(model)


def _filtered[S: Select[Any]](statement: S, filters: RecalculationProposalFilters, now: Instant) -> S:
    proposal = SubmissionRecalculationProposal
    if filters.build_ids:
        statement = statement.where(proposal.build_id.in_(filters.build_ids))
    if filters.statuses:
        conditions = {
            RecalculationProposalStatus.PENDING: and_(proposal.applied_revision.is_(None), proposal.expires_at > now),
            RecalculationProposalStatus.APPLIED: proposal.applied_revision.is_not(None),
            RecalculationProposalStatus.EXPIRED: and_(proposal.applied_revision.is_(None), proposal.expires_at <= now),
        }
        statement = statement.where(or_(*(conditions[status] for status in filters.statuses)))
    return statement


def _recalculation_proposal(model: SubmissionRecalculationProposal) -> RecalculationProposal:
    return RecalculationProposal(
        model.id,
        model.run_id,
        model.owner_account_id,
        model.requested_by_account_id,
        model.source_message_id,
        BuildSpec.from_json(model.spec),
        model.build_id,
        model.expected_revision,
        model.before,
        model.after,
        model.created_at,
        model.expires_at,
        model.approved_by_account_id,
        model.applied_revision,
        model.applied_at,
    )
