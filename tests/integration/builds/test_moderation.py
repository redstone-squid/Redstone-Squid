from functools import partial
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from squid.bootstrap.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.accounts.models import Account
from squid.core.actors import ActingContext, UserActor
from squid.core.builds.application import BuildService
from squid.core.builds.application.issues import ReviewBatch, ReviewPatch
from squid.core.builds.application.moderation import BuildModeration, DoorMissingFacts, Queue
from squid.core.builds.application.review_groups import CleanupQuestion
from squid.core.builds.domain import BuildStatus
from squid.core.builds.domain.door_form import ExpandableDoor
from squid.core.builds.domain.door_needs import MissingDoorFact
from squid.core.builds.domain.expansion import ExpansionFormulas, ExpansionParameter, ExpansionVariant
from squid.core.builds.errors import BuildRevisionMismatchError
from squid.core.builds.history_models import BuildHistoryEntry
from squid.core.builds.models import Build, BuildCredit, Door, OtherBuild
from squid.core.conversations.models import Conversation, ConversationEntry
from squid.core.creators.models import Creator
from squid.core.errors import AuthorizationError, NotFoundError, ValidationError
from squid.core.pagination import FIRST_PAGE
from squid.core.permissions.application import PermissionService
from squid.core.reports.domain import ReportKind, ReportStatus
from squid.core.reports.models import CatalogueReport
from tests.support.build_edits import build_edit_session
from tests.support.creator_credits import creator_of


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
        alex, sam = await creator_of(session, owner.id), await creator_of(session, partner.id)
        for build in builds:
            build.build_credits = [BuildCredit(position=0, name="Alex", creator_id=alex.id, creator_source="reviewed")]
        duplicate.build_credits.append(
            BuildCredit(position=1, name="Sam", creator_id=sam.id, creator_source="reviewed")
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
        return BuildModeration(factory, PermissionService(uow_factory=factory), AsyncMock(), actor=actor)

    service = moderation(staff=True)
    assert [row.build.id for row in (await service.inbox(Queue.FILES)).items] == [duplicate_id]
    questions = (await service.inbox(Queue.QUESTIONS)).items
    assert [(row.build.id, row.asked, row.matches) for row in questions] == [
        (keep_id, True, ()),
        (duplicate_id, True, (keep_id,)),
        (unknown_id, False, ()),
        (unlimited_id, False, ()),
    ]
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
                select(Creator.account_id)
                .join(BuildCredit, BuildCredit.creator_id == Creator.id)
                .where(BuildCredit.build_id == build_id)
                .order_by(BuildCredit.position)
            )
            assert list(owners) == [owner_id, partner_id]
        history = (
            await session.scalars(select(BuildHistoryEntry).where(BuildHistoryEntry.source == "duplicate_resolution"))
        ).all()
        assert {entry.build_id for entry in history} == {keep_id, duplicate_id}
        assert len({entry.operation_id for entry in history}) == 1


async def test_answering_a_description_question_keeps_it_out_of_reports_and_can_be_undone(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with build_edit_session(migrated_session_factory) as session:
        staff = Account()
        session.add(staff)
        await session.flush()
        build = OtherBuild(
            submission_status=BuildStatus.APPROVED, submitter_account_id=staff.id, width=4, height=4, depth=4
        )
        session.add(build)
        await session.flush()
        note = "Description cleanup · volume · revision 1\nStored: 4 x 4 x 4.\nDecision needed: Count the floor?\n\n40 or 50."
        report = CatalogueReport(
            build_id=build.id, kind=ReportKind.INCORRECT_DATA, note=note, reporter_id=None, cleanup_revision=1
        )
        session.add(report)
        await session.flush()
        staff_id, build_id, report_id, revision = staff.id, build.id, report.id, build.revision
    actor = UserActor(account_id=staff_id, is_bot_owner=True)
    factory = partial(SqlAlchemyUnitOfWork, migrated_session_factory, ActingContext.direct(actor))
    moderation = BuildModeration(factory, PermissionService(uow_factory=factory), AsyncMock(), actor=actor)

    async def asked() -> list[CleanupQuestion]:
        async with factory() as uow:
            assert await uow.catalogue_reports.inbox_group(0, all_builds=True, submitter_id=None) == (None, False)
        return [question for queued in (await moderation.review_index()).builds for question in queued.questions]

    assert await asked() == [CleanupQuestion(question="Count the floor?", excerpt="40 or 50.")]
    async with factory() as uow:
        stored = await uow.builds.get(build_id)
    assert stored is not None
    builds = AsyncMock(spec=BuildService)
    builds.get.return_value = stored
    change = ReviewPatch(build_id=build_id, revision=revision, questions=ReportStatus.ACTIONED)
    receipt = await moderation.review_batch(ReviewBatch(changes=[change]), builds)
    assert await asked() == []
    async with migrated_session_factory() as session:
        closed = await session.get(CatalogueReport, report_id)
        assert closed is not None
        assert (closed.status, closed.reviewer_id) == (ReportStatus.ACTIONED, staff_id)
        assert await session.scalar(select(Build.revision).where(Build.id == build_id)) == revision
    await moderation.undo_reviews(receipt, builds)
    assert len(await asked()) == 1
    with pytest.raises(NotFoundError):
        await moderation.undo_reviews(receipt, builds)
