from functools import partial

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from squid.bootstrap.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.accounts.models import Account
from squid.core.actors import ActingContext, UserActor
from squid.core.builds.application.moderation import BuildModeration, DoorMissingFacts, Queue
from squid.core.builds.domain import BuildStatus
from squid.core.builds.domain.door_form import ExpandableDoor
from squid.core.builds.domain.door_needs import MissingDoorFact
from squid.core.builds.domain.expansion import ExpansionFormulas, ExpansionParameter, ExpansionVariant
from squid.core.builds.errors import BuildRevisionMismatchError
from squid.core.builds.history_models import BuildHistoryEntry
from squid.core.builds.models import BuildCredit, Door
from squid.core.conversations.models import Conversation, ConversationEntry
from squid.core.errors import AuthorizationError, ValidationError
from squid.core.pagination import FIRST_PAGE
from squid.core.permissions.application import PermissionService
from tests.support.build_edits import build_edit_session


async def test_moderators_review_and_merge_without_losing_ownership_or_history(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    sessions = migrated_session_factory
    async with build_edit_session(sessions) as session:
        owner = Account()
        partner = Account()
        session.add_all([owner, partner])
        await session.flush()
        builds = [
            Door(
                submitter_account_id=owner.id,
                submission_status=status,
                door_width=2,
                door_height=2,
                orientation="Door",
                width=4,
                height=4,
                depth=4,
                reported_volume=42,
            )
            for status in (BuildStatus.APPROVED, BuildStatus.APPROVED, BuildStatus.PENDING)
        ]
        # One door that expands in an unknown way, and one whose largest size and volume nobody gave.
        growing = ExpansionFormulas(
            parameters=(ExpansionParameter(name="n", minimum=2, initial_steps=(), repeating_steps=(1,)),),
            branches=(ExpansionVariant(opening_width="n", opening_height="3"),),
        )
        unlimited, unknown = (
            Door(
                submitter_account_id=owner.id,
                submission_status=BuildStatus.APPROVED,
                orientation="Door",
                scaling=ExpandableDoor(formulas),
            )
            for formulas in (growing, None)
        )
        keep, duplicate, pending = builds
        builds += [unlimited, unknown]
        for build in builds:
            build.build_credits = [BuildCredit(position=0, name="Alex", account_id=owner.id, account_source="reviewed")]
        duplicate.build_credits.append(
            BuildCredit(position=1, name="Sam", account_id=partner.id, account_source="reviewed")
        )
        session.add_all(builds)
        await session.flush()
        duplicate.extra_info = {
            "schematic_duplicates": [{"tier": "identical", "build_id": keep.id, "footprint_distance": 0.0}],
            "attachment_failures": [{"stage": "download", "attachment_id": "1", "filename": "x", "detail": "missing"}],
        }
        owner_id, partner_id = owner.id, partner.id
        keep_id, duplicate_id, pending_id = keep.id, duplicate.id, pending.id
        unlimited_id, unknown_id = unlimited.id, unknown.id

    def moderation(*, staff: bool) -> BuildModeration:
        actor = UserActor(account_id=owner_id, is_bot_owner=staff)
        factory = partial(SqlAlchemyUnitOfWork, sessions, ActingContext.direct(actor))
        return BuildModeration(factory, PermissionService(uow_factory=factory), actor=actor)

    service = moderation(staff=True)
    inbox = await service.inbox(Queue.PENDING)
    assert [row.build.id for row in inbox.items if row.no_evidence] == [pending_id]
    assert (await service.inbox(Queue.CONFLICT)).total == 2
    assert (await service.inbox(Queue.INCOMPLETE)).total == 4
    assert (await service.inbox(Queue.MEDIA)).total == 1
    assert (await service.inbox(Queue.DUPLICATE)).total == 1
    assert (await service.door_needs(FIRST_PAGE, 20)).items == (
        DoorMissingFacts(unknown_id, (MissingDoorFact.OPENING, MissingDoorFact.VOLUME)),
        DoorMissingFacts(unlimited_id, (MissingDoorFact.VOLUME, MissingDoorFact.LIMITS)),
    )
    with pytest.raises(ValidationError):
        await service.preview(keep_id, pending_id)
    pair = await service.preview(keep_id, duplicate_id)
    with pytest.raises(AuthorizationError):
        await moderation(staff=False).merge(pair)
    await service.merge(pair)
    with pytest.raises(BuildRevisionMismatchError):
        await service.merge(pair)
    async with sessions() as session:
        stored = await session.get(Door, duplicate_id)
        assert stored is not None
        assert stored.submission_status == BuildStatus.REJECTED
        reasons = await session.scalars(
            select(ConversationEntry.reasons)
            .join(Conversation, Conversation.id == ConversationEntry.conversation_id)
            .where(Conversation.build_id == duplicate_id)
        )
        assert list(reasons) == [[{"code": "duplicate", "build_id": keep_id}]]
        for build_id in (keep_id, duplicate_id):
            owners = await session.scalars(
                select(BuildCredit.account_id).where(BuildCredit.build_id == build_id).order_by(BuildCredit.position)
            )
            assert list(owners) == [owner_id, partner_id]
        history = (
            await session.scalars(select(BuildHistoryEntry).where(BuildHistoryEntry.source == "duplicate_resolution"))
        ).all()
        assert {entry.build_id for entry in history} == {keep_id, duplicate_id}
        assert len({entry.operation_id for entry in history}) == 1
