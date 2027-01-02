"""Build receipts preserve audit history and fence every aggregate change."""

import gzip
import hashlib
import math
from collections.abc import Callable
from dataclasses import replace
from functools import partial
from pathlib import Path
from typing import Literal, cast
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import anyio
import pytest
from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from whenever import Instant, TimeDelta

from squid.bootstrap.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.accounts.domain import IdentityProvider
from squid.core.accounts.models import Account, AccountIdentity
from squid.core.actors import ActingContext, Actor, AnonymousActor, UserActor, WorkerActor
from squid.core.artifacts.infrastructure import LocalArtifactStore
from squid.core.attachments.service import AttachmentService, Original
from squid.core.auth.application.viewer import ViewerQueries
from squid.core.auth.infrastructure.viewer import PostgresViewerRepository
from squid.core.builds.application import BuildService
from squid.core.builds.application.category_edits import BUILD_CATEGORY_EDIT, BuildCategoryEdit
from squid.core.builds.application.edit_values import BuildState
from squid.core.builds.application.edits import BUILD_EDIT, BUILD_STATUS_EDIT, BuildFieldsEdit, BuildStatusEdit
from squid.core.builds.application.issues import ReviewBatch, ReviewPatch
from squid.core.builds.application.locks import BuildLockService, BuildLockTracker
from squid.core.builds.application.moderation import BuildModeration
from squid.core.builds.application.restrictions import RestrictionService
from squid.core.builds.application.tag_service import BuildTagService
from squid.core.builds.domain import BuildStatus
from squid.core.builds.domain.credits import Credit, CreditedName, CreditKind, CreditRole, ProviderIdentity
from squid.core.builds.domain.models import BuildKind
from squid.core.builds.errors import BuildNotFoundError
from squid.core.builds.form import CheckedInFormManifestRegistry, SubmissionOrigin
from squid.core.builds.history_models import BuildHistoryEntry
from squid.core.builds.models import Build, BuildSourceMessage, Door, Entrance, Extender, OtherBuild
from squid.core.cache import TtlCache
from squid.core.conversations.application import CaseForum, Conversations
from squid.core.conversations.domain import (
    UNANSWERED_LIMIT,
    Awaiting,
    EntryKind,
    EventKind,
    ForumMessage,
    NewEntry,
    OutdatedVote,
    Subject,
)
from squid.core.conversations.errors import AwaitingStaffError
from squid.core.conversations.reasons import ReasonChoice
from squid.core.creators.models import Creator
from squid.core.edits.application import EditExecutor
from squid.core.edits.domain import (
    EditCommand,
    EditResult,
    EditTarget,
    EditValues,
    LatestRevision,
    Revision,
    RevisionConflictError,
)
from squid.core.errors import AuthorizationError, NotFoundError, ValidationError
from squid.core.events import DomainEvent
from squid.core.media.application.build_media import PublishedBuildMedia
from squid.core.media.application.jobs import MediaProcessingJobService, MediaStorageCleanup
from squid.core.media.domain import MediaLimits
from squid.core.media.domain.jobs import MediaJobStatus, OriginalState
from squid.core.messages.application import MessageService
from squid.core.messages.domain import MessageSnapshot
from squid.core.messages.models import Message
from squid.core.notifications.domain import NotificationKind, NotificationMessage, NotifiedEntry
from squid.core.notifications.models import InboxNotification, NotificationDeliveryRecord, NotificationProfile
from squid.core.pagination import FIRST_PAGE
from squid.core.permissions.application.services import PermissionService
from squid.core.permissions.domain import BuiltinRoleKeys
from squid.core.permissions.domain.catalogue import (
    BUILD_SUBMISSION_CREATE,
    BUILD_SUBMISSION_EDIT,
    BUILD_SUBMISSION_RECLASSIFY,
)
from squid.core.permissions.models import PermissionGrant, PermissionRole, PermissionRoleAssignment
from squid.core.records.application.preview import CandidateCache
from squid.core.schematics.application import IngestedSchematic, SchematicPreviewService
from squid.core.schematics.application.services import SchematicService
from squid.core.schematics.application.storage import SchematicStorageService
from squid.core.schematics.domain.flight import Launch, LaunchStep
from squid.core.schematics.domain.models import ANALYSIS_SCHEMA_VERSION, SchematicFormat
from squid.core.schematics.errors import SchematicNotFoundError
from squid.core.settings.domain.runtime import RuntimeSettings
from squid.core.settings.infrastructure.repository import ensure_server_settings
from squid.core.settings.models import RuntimeSetting
from squid.core.submissions.application.build_drafts import BuildDraftEditor
from squid.core.submissions.application.build_splits import BuildSplits, SplitFile
from squid.core.submissions.application.decisions import SubmissionReviews
from squid.core.submissions.application.drafts import SubmissionDraftService
from squid.core.submissions.application.reviews import ReviewReason, ReviewView
from squid.core.submissions.domain import DraftChange, DraftChangeKey, DraftStatus, FieldOperation, FieldOperationKind
from squid.core.submissions.domain.build_edit import EditFileSelection, SchematicLaunchChange
from squid.core.submissions.domain.changes import SubmissionChange
from squid.core.submissions.domain.finalization import (
    SchematicRightsPolicy,
    SubmissionSchematicLicense,
    SubmissionSchematicVisibility,
)
from squid.core.submissions.domain.schematics import DraftSchematic, DraftSchematicState
from squid.core.submissions.errors import SubmissionNotPendingError
from squid.core.submissions.models.entities import SubmissionDraft
from squid.core.submissions.models.reviews import BuildSubmission
from squid.core.tags.domain import TagAuthority, TagModerationStatus, TagSemanticKind, TagValueType
from squid.core.tags.models import TagApplicability, TagDefinition
from squid.core.voting.application.services import VoteService
from squid.core.voting.domain import BuildEditVoteTarget, Thresholds, VoteChoice, VoteKind, Voter, VoteSessionResult
from squid.core.voting.models import Vote, VoteSessionOption
from squid.worker.events import ApplyBuildVoteOutcomeHandler
from tests.integration.media.test_jobs_repository import (
    DRAFT_ID,
    completed_artifacts,
    create_submission_draft,
    enqueue_upload,
    upload,
)
from tests.support.build_edits import build_edit_session
from tests.support.creator_credits import creator_of
from tests.support.database import TEST_WORKER, acting_as, edit_executor
from tests.support.releases import declared
from tests.support.submission_form import Forms
from tests.support.submission_targets import seed_account_and_version
from tests.unit.schematics.fakes import FakeSchematicAnalyzer, FakeVersionResolver, make_analysis


async def setup(
    sessions: async_sessionmaker[AsyncSession],
) -> tuple[Callable[..., BuildService], Callable[..., EditExecutor[SqlAlchemyUnitOfWork]], UserActor, Build]:
    """Seed a pending build and return openers for the build service and edit executor."""
    account_id = await seed_account_and_version(sessions)
    factory = partial(SqlAlchemyUnitOfWork, sessions, TEST_WORKER)

    def service(*, actor: Actor) -> BuildService:
        return BuildService(
            BuildLockService(uow_factory=factory, tracker=BuildLockTracker()),
            RestrictionService(uow_factory=factory, definitions=TtlCache(ttl_seconds=math.inf)),
            BuildTagService(uow_factory=factory),
            uow_factory=factory,
            permissions=PermissionService(uow_factory=factory),
            actor=actor,
        )

    def executor(*, context: ActingContext) -> EditExecutor[SqlAlchemyUnitOfWork]:
        return EditExecutor(
            acting_as(factory, context), {BUILD_EDIT: BuildFieldsEdit(service(actor=context.effective))}
        )

    build = OtherBuild(
        submitter_account_id=account_id,
        submission_status=BuildStatus.PENDING,
        version_spec_json=declared("Java 1.21.0"),
        description="original",
    )
    async with factory() as uow, uow.builds.editing(actor=account_id, source="test"):
        await uow.builds.save(build)
        await uow.commit()
    return (
        service,
        executor,
        UserActor(account_id=account_id),
        build,
    )


async def test_moderator_changes_category_in_place_and_archives_old_timings(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    sessions = migrated_session_factory
    factory = partial(SqlAlchemyUnitOfWork, sessions, TEST_WORKER)
    service, _, actor, _ = await setup(sessions)
    account_id = actor.require_account_id()
    edits = EditExecutor(
        acting_as(factory, ActingContext.direct(actor)),
        {BUILD_CATEGORY_EDIT: BuildCategoryEdit(service(actor=actor), PermissionService(uow_factory=factory))},
    )
    door = Door(
        submitter_account_id=account_id,
        submission_status=BuildStatus.APPROVED,
        width=9,
        door_width=3,
        door_height=4,
        normal_opening_time=12,
        credits=[Credit(who=CreditedName("Builder"))],
        version_spec_json=declared("Java 1.21.0"),
        display_name="Example",
    )
    async with factory() as uow, uow.builds.editing(actor=account_id, source="test"):
        await uow.builds.save(door)
        await uow.commit()

    target = EditTarget.build(door.id)
    request = EditValues.of({"category": "extender", "extender": {"extension_length": 5}})
    command = EditCommand(BUILD_CATEGORY_EDIT, (Revision(target, door.revision),), request)
    with pytest.raises(AuthorizationError):
        await edits.execute(command)

    async with sessions.begin() as session:
        session.add(PermissionGrant(pattern=BUILD_SUBMISSION_RECLASSIFY.name, effect=1, subject_account_id=account_id))
        session.add(
            TagDefinition(
                stable_key="regular",
                display_name="Regular",
                authority=TagAuthority.OFFICIAL,
                semantic_kind=TagSemanticKind.PATTERN,
                value_type=TagValueType.NONE,
                moderation_status=TagModerationStatus.APPROVED,
                applicabilities=[TagApplicability(build_kind="extender")],
            )
        )

    result = await edits.execute(command)
    assert result.outcome.final
    assert (await edits.execute(command)).replayed
    assert result.outcome.revisions == (Revision(target, door.revision + 2),)
    with pytest.raises(RevisionConflictError):
        await edits.execute(EditCommand(BUILD_CATEGORY_EDIT, command.expected, request))
    async with factory() as uow:
        extender = await uow.builds.get(door.id)
        assert isinstance(extender, Extender)
        assert extender.extension_length == 5
        assert extender.patterns == ["Regular"]
        assert extender.orientation is None
        assert extender.width == 9
        assert extender.credits == door.credits
        assert extender.versions == door.versions
        assert extender.display_name == door.display_name
        history = await uow.build_history.list_history(door.id)
        latest = history.items[0]
        entry = await uow.build_history.get_history_entry(door.id, latest.id)
        assert entry is not None
        assert entry.before is not None
        assert entry.after is not None
        doors = entry.before.payload["doors"]
        assert isinstance(doors, dict)
        assert doors["normal_opening_time"] == 12
        assert entry.after.payload["doors"] is None


async def test_credited_creator_proposes_published_changes_and_vote_applies_the_exact_patch(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    factory = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)
    service, executor, owner, build = await setup(migrated_session_factory)
    async with migrated_session_factory.begin() as session:
        creator = Account()
        session.add(creator)
        await session.flush()
        identity = AccountIdentity.discord(123)
        identity.account_id = creator.id
        session.add_all([identity, Creator.for_account(creator)])
        # The single ballot below decides the edit, which the default quorum would not allow.
        session.add(RuntimeSetting(id=1, **RuntimeSettings(build_vote_quorum=1).model_dump()))
    async with factory() as uow, uow.builds.editing(actor=owner.require_account_id(), source="test"):
        credited = await uow.builds.get_for_update(build.id)
        assert credited is not None
        credited.credits = [Credit(who=ProviderIdentity(kind=CreditKind.DISCORD, name="Creator", subject="123"))]
        await uow.builds.save(credited)
        await uow.commit()
    await service(actor=WorkerActor(worker_name="events.core.vote_session.closed")).approve(build.id, source="test")
    actor = UserActor(account_id=creator.id)
    current = await service(actor=AnonymousActor()).get(build.id)
    assert current is not None
    assert current.is_maintainer(actor.account_id)
    target = EditTarget.build(build.id)

    credits = [credit.to_json() for credit in current.credits]
    async with migrated_session_factory.begin() as session:
        nominee = (await creator_of(session, owner.require_account_id())).public_id
    credits.append(Credit(who=CreditedName("Helper"), proposed_creator_id=nominee).to_json())
    command = EditCommand(
        BUILD_EDIT,
        (Revision(target, current.revision),),
        EditValues.of(
            {"dimensions": [1, 2, 3], "description": "reviewed", "credits": credits, "comment": " Remeasured in game "}
        ),
    )
    result = await executor(context=ActingContext.direct(actor)).execute(command)
    vote_id = result.outcome.review_vote_id
    assert vote_id is not None
    assert not result.outcome.changed
    assert (await executor(context=ActingContext.direct(actor)).execute(command)).outcome.review_vote_id == vote_id
    async with migrated_session_factory() as session:
        submission = (
            await session.scalars(select(BuildSubmission).where(BuildSubmission.edit_vote_id == vote_id))
        ).one()
        assert submission.submitter_account_id == creator.id
        assert submission.base_revision == current.revision
        assert submission.content["patch"] == {"dimensions": [1, 2, 3], "description": "reviewed", "credits": credits}
        assert submission.content["comment"] == "Remeasured in game"
    published = await service(actor=AnonymousActor()).get(build.id)
    assert published is not None
    assert published.description == "original"
    assert published.revision == current.revision
    snapshot = await VoteService(uow_factory=factory, actor=AnonymousActor()).get_session(vote_id)
    assert snapshot is not None
    assert snapshot.kind is VoteKind.BUILD_EDIT
    assert isinstance(snapshot.target, BuildEditVoteTarget)
    async with factory() as uow:
        option = next(option for option in snapshot.menu.options if option.choice is VoteChoice.APPROVE)
        assert owner.account_id is not None
        mutation = await uow.votes.cast_vote(vote_id, Voter.account(owner.account_id), option, 3)
        assert mutation is not None
        await uow.commit()
    closed = await VoteService(uow_factory=factory, actor=AnonymousActor()).get_session(vote_id)
    assert closed is not None
    assert closed.result is VoteSessionResult.APPROVED
    worker = ActingContext.worker("events.core.vote_session.closed")
    handler = ApplyBuildVoteOutcomeHandler(
        VoteService(uow_factory=factory, actor=worker.effective), service(actor=worker.effective)
    )
    event = DomainEvent(
        id=1,
        event_type="vote_session.closed",
        aggregate_kind="vote_session",
        aggregate_id=vote_id,
        occurred_at=Instant.now(),
    )
    await handler.handle(event)
    await handler.handle(event)
    updated = await service(actor=AnonymousActor()).get(build.id)
    assert updated is not None
    assert updated.dimensions == (1, 2, 3)
    assert updated.description == "reviewed"
    assert [(credit.name, credit.creator_id == nominee) for credit in updated.credits] == [
        ("Creator", False),
        ("Helper", True),
    ]
    assert updated.submission_status is BuildStatus.APPROVED
    async with migrated_session_factory() as session:
        views = PostgresViewerRepository(lambda: session)
        detail = await views.submission(submission.id, creator.id)
        assert detail is not None
        assert detail.comment == "Remeasured in game"
        assert detail.submission.status == "approved"
        assert detail.submission.decided_revision == updated.revision
        assert detail.base_revision == current.revision
        assert detail.reviewed_facts["description"] == "original"
        assert detail.vote_session_id is not None
        assert await views.submission(submission.id, creator.id, detail.vote_session_id) == detail
        assert await views.submission(submission.id, creator.id, detail.vote_session_id + 1) is None
        assert await views.submission(submission.id, owner.account_id) is None
        assert [row.id for row in (await views.submissions(creator.id, FIRST_PAGE, 10)).items] == [submission.id]
        assert [row.build_id for row in (await views.portfolio(creator.id, FIRST_PAGE, 10)).items] == [build.id]
        applications = await session.scalars(
            select(BuildHistoryEntry).where(
                BuildHistoryEntry.correlation_kind == "vote_session",
                BuildHistoryEntry.correlation_id == str(vote_id),
            )
        )
        assert applications.one().comment == "Remeasured in game"


@pytest.mark.parametrize("latest", [False, True])
async def test_build_receipts_restore_children_and_unresolved_tags_in_one_audit_entry(
    latest: bool,
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    sessions = migrated_session_factory
    service, executor, actor, build = await setup(sessions)
    assert build.id is not None
    before = BuildState.of(build).values()
    result = await executor(context=ActingContext.direct(actor)).execute(
        EditCommand(
            BUILD_EDIT,
            (
                LatestRevision(EditTarget.build(build.id))
                if latest
                else Revision(EditTarget.build(build.id), build.revision),
            ),
            EditValues.of(
                {
                    "comment": "Updated from the latest schematic",
                    "description": "edited",
                    "links": [{"url": "https://example.test/image.png", "media_type": "image"}],
                    "component_restrictions": ["Previously unknown restriction"],
                }
            ),
        )
    )
    assert result.receipt is not None
    current = await service(actor=actor).get(build.id)
    assert current is not None
    assert current.revision == result.outcome.revisions[0].value
    assert current.unresolved.restriction_names() == ("Previously unknown restriction",)
    undone = await executor(context=ActingContext.direct(actor)).execute(result.receipt.undo(result.outcome.revisions))
    assert undone.receipt is not None
    restored = await service(actor=actor).get(build.id)
    assert restored is not None
    assert BuildState.of(restored).values() == before
    redone = await executor(context=ActingContext.direct(actor)).execute(result.receipt.redo(undone.outcome.revisions))
    assert redone.receipt is not None
    assert redone.receipt.after == result.receipt.after
    assert redone.outcome.revisions[0].value > undone.outcome.revisions[0].value > result.outcome.revisions[0].value
    async with sessions() as session:
        entries = (await session.scalars(select(BuildHistoryEntry).order_by(BuildHistoryEntry.id))).all()
        assert [entry.comment for entry in entries] == [None, "Updated from the latest schematic", None, None]
        assert entries[1].correlation_kind == "edit_operation"
        assert entries[1].correlation_id == str(result.outcome.operation_id)
    replay = await executor(context=ActingContext.direct(actor)).execute(result.receipt.command)
    assert replay.replayed
    assert replay.outcome == result.outcome


async def test_competing_build_edits_and_unrelated_child_write_fence_undo(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    sessions = migrated_session_factory
    service, executor, actor, build = await setup(sessions)
    assert build.id is not None
    expected = (Revision(EditTarget.build(build.id), build.revision),)
    results: list[EditResult | RevisionConflictError] = []

    async def edit(changes: dict) -> None:
        try:
            results.append(
                await executor(context=ActingContext.direct(actor)).execute(
                    EditCommand(BUILD_EDIT, expected, EditValues.of(changes))
                )
            )
        except RevisionConflictError as error:
            results.append(error)

    async with anyio.create_task_group() as group:
        group.start_soon(edit, {"description": "edited"})
        group.start_soon(edit, {"links": [{"url": "https://example.test/image.png", "media_type": "image"}]})
    assert sum(isinstance(value, RevisionConflictError) for value in results) == 1
    saved = next(value for value in results if isinstance(value, EditResult))
    assert saved.receipt is not None
    async with build_edit_session(sessions) as session:
        await session.execute(
            text(
                "INSERT INTO build_links (build_id, url, media_type) VALUES (:id, 'https://example.test/other.png', 'image')"
            ),
            {"id": build.id},
        )
    with pytest.raises(RevisionConflictError):
        await executor(context=ActingContext.direct(actor)).execute(saved.receipt.undo(saved.outcome.revisions))
    current = await service(actor=actor).get(build.id)
    assert current is not None
    async with sessions.begin() as session:
        other = Account()
        session.add(other)
        await session.flush()
        outsider = UserActor(account_id=other.id)
    assert await service(actor=outsider).get(build.id) is None
    with pytest.raises(BuildNotFoundError):
        await executor(context=ActingContext.direct(outsider)).execute(
            saved.receipt.undo((Revision(EditTarget.build(build.id), current.revision),))
        )


@pytest.mark.parametrize("decision", ["approve", "reject", "request_changes"])
async def test_staff_decide_a_proposed_edit_without_waiting_for_its_vote(
    migrated_session_factory: async_sessionmaker[AsyncSession],
    decision: Literal["approve", "reject", "request_changes"],
) -> None:
    factory = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)
    service, executor, owner, build = await setup(migrated_session_factory)
    async with migrated_session_factory.begin() as session:
        creator = Account()
        session.add(creator)
        await session.flush()
        identity = AccountIdentity.discord(123)
        identity.account_id = creator.id
        session.add_all([identity, Creator.for_account(creator)])
    async with factory() as uow, uow.builds.editing(actor=owner.require_account_id(), source="test"):
        credited = await uow.builds.get_for_update(build.id)
        assert credited is not None
        credited.credits = [Credit(who=ProviderIdentity(kind=CreditKind.DISCORD, name="Creator", subject="123"))]
        await uow.builds.save(credited)
        await uow.commit()
    await service(actor=WorkerActor(worker_name="events.core.vote_session.closed")).approve(build.id, source="test")
    current = await service(actor=AnonymousActor()).get(build.id)
    assert current is not None
    proposal = await executor(context=ActingContext.direct(UserActor(account_id=creator.id))).execute(
        EditCommand(
            BUILD_EDIT,
            (Revision(EditTarget.build(build.id), current.revision),),
            EditValues.of({"dimensions": [1, 2, 3], "comment": "Remeasured"}),
        )
    )
    vote_id = proposal.outcome.review_vote_id
    assert vote_id is not None
    async with migrated_session_factory() as session:
        submission_id = await session.scalar(select(BuildSubmission.id).where(BuildSubmission.edit_vote_id == vote_id))
    assert submission_id is not None
    permissions = PermissionService(uow_factory=factory)
    staff = UserActor(account_id=owner.account_id, is_bot_owner=True)
    views = ViewerQueries(factory, permissions, actor=staff)
    reviews = SubmissionReviews(views, AsyncMock(), factory, permissions, builds=service(actor=staff), actor=staff)

    pending = await views.submission(submission_id)
    assert (pending.can_approve, pending.can_reject) == (True, True)
    assert pending.changes == (SubmissionChange("dimensions", [None, None, None], [1, 2, 3]),)
    reasons = [] if decision == "approve" else [ReasonChoice(code="other")]
    result = await reviews.decide(
        submission_id, current.revision, decision, uuid4(), reasons=reasons, message="Show the reset."
    )

    updated = await service(actor=AnonymousActor()).get(build.id)
    assert updated is not None
    vote = await VoteService(uow_factory=factory, actor=AnonymousActor()).get_session(vote_id)
    assert vote is not None
    if decision == "approve":
        assert (result.submission.status, result.submission.decided_revision) == ("approved", updated.revision)
        assert updated.dimensions == (1, 2, 3)
        assert vote.result is VoteSessionResult.APPROVED
    elif decision == "reject":
        assert result.submission.status == "rejected"
        assert updated.revision == current.revision
        assert vote.result is VoteSessionResult.DENIED
    else:
        assert result.submission.status == "changes_requested"
        assert vote.result is VoteSessionResult.CANCELLED
    assert vote.decided_by_staff
    assert (result.can_approve, result.can_reject) == (False, False)
    # The edit's author reads the decision in the edit's own conversation.
    proposer = Conversations(factory, permissions, actor=UserActor(account_id=creator.id))
    [entry] = (await proposer.timeline(submission_id)).entries
    event = {
        "approve": EventKind.APPROVED,
        "reject": EventKind.REJECTED,
        "request_changes": EventKind.CHANGES_REQUESTED,
    }
    assert (entry.event, entry.body, entry.reasons) == (event[decision], "Show the reset.", tuple(reasons))
    if decision == "request_changes":
        assert await proposer.requested_changes(build.id) == entry
        # Proposing again revises the same edit under a new vote.
        revised = await executor(context=ActingContext.direct(UserActor(account_id=creator.id))).execute(
            EditCommand(
                BUILD_EDIT,
                (Revision(EditTarget.build(build.id), current.revision),),
                EditValues.of({"dimensions": [1, 2, 4]}),
            )
        )
        again = await views.submission(submission_id)
        assert (again.vote_session_id, again.submission.status) == (revised.outcome.review_vote_id, "pending")
        assert again.changes == (SubmissionChange("dimensions", [None, None, None], [1, 2, 4]),)
        assert [entry.event for entry in (await proposer.timeline(submission_id)).entries] == [
            EventKind.CHANGES_REQUESTED,
            EventKind.RESUBMITTED,
        ]
        # The revised edit waits on staff until it is withdrawn.
        [waiting] = (await views.reviewed_submissions(ReviewView.OPEN, FIRST_PAGE, 10)).items
        assert (waiting.submission.id, waiting.reason) == (submission_id, ReviewReason.REPLY)
        author = UserActor(account_id=creator.id)
        withdrawal = SubmissionReviews(
            ViewerQueries(factory, permissions, actor=author),
            AsyncMock(),
            factory,
            permissions,
            builds=AsyncMock(),
            actor=author,
        )
        await withdrawal.withdraw(submission_id)
        assert (await views.reviewed_submissions(ReviewView.OPEN, FIRST_PAGE, 10)).total == 0
        assert await proposer.requested_changes(build.id) is None
        return
    with pytest.raises(SubmissionNotPendingError):
        await reviews.decide(submission_id, current.revision, decision, uuid4())


async def test_staff_ask_for_changes_and_the_author_edit_returns_the_build_to_review(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    sessions = migrated_session_factory
    service, _, owner, build = await setup(sessions)
    factory = partial(SqlAlchemyUnitOfWork, sessions, TEST_WORKER)
    permissions = PermissionService(uow_factory=factory)
    registry = CheckedInFormManifestRegistry()
    manifest = await registry.edit(locale="en")
    caps = frozenset(f.required_capability for f in manifest.fields_for("other") if f.required_capability)

    def draft_editor(actor: UserActor) -> BuildDraftEditor:
        opened = acting_as(factory, ActingContext.direct(actor))
        checks = PermissionService(uow_factory=opened)
        drafts = SubmissionDraftService(registry, permissions=checks, uow_factory=opened, actor=actor)
        return BuildDraftEditor(drafts, service(actor=actor), Forms(), checks, opened, tags=Mock(), actor=actor)

    async with sessions.begin() as session:
        moderator, other = Account(), Account()
        session.add_all([moderator, other])
        await session.flush()
        stranger_id = other.id
        session.add_all(
            PermissionGrant(pattern=BUILD_SUBMISSION_CREATE.name, effect=1, subject_account_id=account_id)
            for account_id in (owner.account_id, stranger_id)
        )
        submission_id = await session.scalar(select(BuildSubmission.id).where(BuildSubmission.build_id == build.id))
    assert submission_id is not None
    async with factory() as uow:
        vote_id = await uow.votes.get_or_create_build_submission_session(
            author_account_id=owner.require_account_id(),
            thresholds=Thresholds(3, -3),
            staff_review_at=Instant.now(),
            build_id=build.id,
            changes=[],
        )
        await uow.commit()
    async with sessions.begin() as session:
        option = await session.scalar(
            select(VoteSessionOption.identifier).where(
                VoteSessionOption.vote_session_id == vote_id, VoteSessionOption.choice == VoteChoice.APPROVE
            )
        )
        assert option is not None
        session.add(Vote(vote_session_id=vote_id, account_id=stranger_id, option_identifier=option, weight=1))
    staff = UserActor(account_id=moderator.id, is_bot_owner=True)
    reviews = SubmissionReviews(
        ViewerQueries(factory, permissions, actor=staff),
        edit_executor(factory, {BUILD_STATUS_EDIT: BuildStatusEdit(permissions)})(actor=staff),
        factory,
        permissions,
        builds=service(actor=staff),
        actor=staff,
    )

    def conversations(actor: Actor) -> Conversations:
        return Conversations(factory, permissions, actor=actor)

    async with sessions.begin() as session:
        admin = await session.scalar(
            select(PermissionRole.id).where(PermissionRole.builtin_key == BuiltinRoleKeys.GLOBAL_ADMIN)
        )
        assert admin is not None
        session.add_all(
            [
                NotificationProfile(account_id=owner.require_account_id(), web_enabled=True),
                PermissionRoleAssignment(role_id=admin, subject_account_id=moderator.id),
                NotificationProfile(account_id=moderator.id, web_enabled=True, dm_enabled=True),
                AccountIdentity(
                    account_id=moderator.id, provider=IdentityProvider.DISCORD, subject="700000000000000099"
                ),
            ]
        )
        before = await session.scalar(select(func.max(DomainEvent.id)))
    with pytest.raises(ValidationError):
        await reviews.decide(submission_id, build.revision, "request_changes", uuid4())
    asked = [ReasonChoice(code="details", fields=["description"])]
    result = await reviews.decide(submission_id, build.revision, "request_changes", uuid4(), reasons=asked)

    assert result.submission.status == "changes_requested"
    async with factory() as uow:
        vote = await uow.votes.get(vote_id)
    assert vote is not None
    assert vote.result is VoteSessionResult.CANCELLED
    await conversations(staff).post(submission_id, EntryKind.NOTE, "Probably fine once described")
    await conversations(staff).post(
        submission_id, EntryKind.MESSAGE, "Say what it does", field="description", signed_as_staff=True
    )
    with pytest.raises(AuthorizationError):
        await conversations(owner).post(submission_id, EntryKind.NOTE, "Let me in")
    await conversations(owner).post(submission_id, EntryKind.MESSAGE, "On it")
    seen = await conversations(owner).timeline(submission_id)
    assert [entry.field for entry in seen.entries] == [None, "description", None]
    # The author sees no note, and the signed reply names no one.
    assert [(entry.kind, entry.author is None) for entry in seen.entries] == [
        (EntryKind.EVENT, False),
        (EntryKind.MESSAGE, True),
        (EntryKind.MESSAGE, False),
    ]
    assert seen.awaiting is Awaiting.STAFF
    assert (seen.notes, seen.as_staff) == (False, False)
    requested = await conversations(owner).requested_changes(build.id)
    assert requested is not None
    assert requested.reasons == tuple(asked)

    # Staff fixing something themselves leaves the request with the author, and can still decide.
    await edit_executor(factory, {BUILD_EDIT: BuildFieldsEdit(service(actor=staff))})(actor=staff).execute(
        EditCommand(
            BUILD_EDIT,
            (LatestRevision(EditTarget.build(build.id)),),
            EditValues.of({"display_name": "Tidied"}),
            uuid4(),
        )
    )
    detail = await ViewerQueries(factory, permissions, actor=staff).submission(submission_id)
    assert (detail.submission.status, detail.can_approve) == ("changes_requested", True)
    timeline = await conversations(staff).timeline(submission_id)
    assert (timeline.entries[-1].event, timeline.awaiting) == (EventKind.EDITED, Awaiting.STAFF)
    assert timeline.entries[-1].changes == (SubmissionChange("display_name", build.display_name, "Tidied"),)

    stranger = UserActor(account_id=stranger_id)
    with pytest.raises(BuildNotFoundError):
        await draft_editor(stranger).open(build.id, caps, "en")
    draft = await draft_editor(owner).create(build.id, "other", caps, "en")
    assert draft.edit_source is not None
    assert draft.edit_source.submission_id == submission_id
    # Only staff may change who a pending build credits.
    assert "credits" not in draft.edit_source.answers
    staff_draft, _ = await draft_editor(staff).open(build.id, caps, "en")
    assert staff_draft.edit_source is not None
    assert "credits" in staff_draft.edit_source.answers
    await draft_editor(owner).drafts.apply_change(
        draft.snapshot.id,
        DraftChange(
            0,
            "web:browser",
            DraftChangeKey("describe"),
            (FieldOperation(uuid4(), "description", FieldOperationKind.SET, "A door"),),
        ),
        locale="en",
    )
    edited = await draft_editor(owner).finish(draft.snapshot.id)
    assert (edited.review_vote_id, edited.submission_id) == (None, submission_id)
    revision = edited.revision

    detail = await ViewerQueries(factory, permissions, actor=staff).submission(submission_id)
    assert detail.submission.status == "pending"
    timeline = await conversations(staff).timeline(submission_id)
    assert len(timeline.entries) == 6
    assert [version.number for version in timeline.versions] == [1, 2, 3]
    assert {change.field for change in timeline.versions[0].since} == {"display_name", "description"}
    assert timeline.versions[1].since == (SubmissionChange("description", "original", "A door"),)
    # Voters learn what changed and why, but not who submitted it, what anyone wrote or what text was replaced.
    async with factory() as uow:
        await uow.votes.get_or_create_build_submission_session(
            author_account_id=owner.require_account_id(),
            thresholds=Thresholds(3, -3),
            staff_review_at=Instant.now(),
            build_id=build.id,
            changes=[],
        )
        await uow.commit()
    voter = await conversations(stranger).voter_timeline(submission_id)
    assert voter.outdated_vote == OutdatedVote(1, VoteChoice.APPROVE)
    assert [(entry.event, entry.author is None, entry.body) for entry in voter.entries] == [
        (EventKind.CHANGES_REQUESTED, False, None),
        (EventKind.EDITED, False, None),
        (EventKind.RESUBMITTED, True, None),
    ]
    assert voter.versions[1].since == (SubmissionChange("description", None, None),)
    assert (timeline.notes, timeline.as_staff) == (True, True)
    assert (timeline.entries[-1].event, timeline.awaiting) == (EventKind.RESUBMITTED, Awaiting.STAFF)
    assert await conversations(owner).requested_changes(build.id) is None

    # Changes nobody answers in time reject the build, which settles its submission. The clock
    # runs only while the author owes the answer.
    await reviews.decide(submission_id, revision, "request_changes", uuid4(), reasons=asked)
    assert (await conversations(owner).timeline(submission_id)).awaiting is Awaiting.AUTHOR
    timeout = SubmissionReviews(
        ViewerQueries(factory, permissions, actor=staff),
        edit_executor(factory, {})(actor=staff),
        factory,
        permissions,
        builds=service(actor=staff),
        actor=WorkerActor(worker_name="unanswered-changes"),
    )
    await conversations(owner).post(submission_id, EntryKind.MESSAGE, "Which part?")
    assert await timeout.reject_unanswered(before=Instant.now() + TimeDelta(seconds=1)) == 0
    await conversations(staff).post(submission_id, EntryKind.MESSAGE, "The description")
    assert await timeout.reject_unanswered(before=Instant.from_utc(2000, 1, 1)) == 0
    assert await timeout.reject_unanswered(before=Instant.now() + TimeDelta(seconds=1)) == 1
    rejected = await ViewerQueries(factory, permissions, actor=staff).submission(submission_id)
    assert rejected.submission.status == "rejected"

    # The rejection was Squid's last entry, so the author may write five times and then waits.
    for _ in range(UNANSWERED_LIMIT):
        await conversations(owner).post(submission_id, EntryKind.MESSAGE, "Why?")
    with pytest.raises(AwaitingStaffError):
        await conversations(owner).post(submission_id, EntryKind.MESSAGE, "Hello?")
    queue = ViewerQueries(factory, permissions, actor=staff)
    [waiting] = (await queue.reviewed_submissions(ReviewView.OPEN, FIRST_PAGE, 10)).items
    assert (waiting.submission.id, waiting.reason) == (submission_id, ReviewReason.REPLY)

    # The author hears every staff message and request, and the reasons for the rejection, but no note.
    async with sessions() as session:
        events = (await session.scalars(select(DomainEvent).where(DomainEvent.id > (before or 0)))).all()
        session.expunge_all()
    for event in events:
        async with factory() as uow:
            await uow.notifications.materialize(event)
            await uow.commit()
    async with sessions() as session:
        inbox = (
            await session.scalars(
                select(InboxNotification)
                .where(InboxNotification.account_id == owner.require_account_id())
                .order_by(InboxNotification.id)
            )
        ).all()
    entries = [NotificationMessage.from_payload(item.kind, item.payload).entry for item in inbox]
    assert [
        (item.kind, entry and entry.event, entry and entry.reasons) for item, entry in zip(inbox, entries, strict=True)
    ] == [
        (NotificationKind.CASE_UPDATE, EventKind.CHANGES_REQUESTED, ("details",)),
        (NotificationKind.CASE_UPDATE, None, ()),
        (NotificationKind.CASE_UPDATE, EventKind.CHANGES_REQUESTED, ("details",)),
        (NotificationKind.CASE_UPDATE, None, ()),
        (NotificationKind.BUILD_DENIED, EventKind.REJECTED, ("no_response",)),
    ]
    assert entries[1] == NotifiedEntry(body="Say what it does")
    # Staff hear of the author's seven replies once, in the inbox only.
    async with sessions() as session:
        replies = (
            await session.scalars(
                select(InboxNotification).where(
                    InboxNotification.account_id == moderator.id,
                    InboxNotification.kind == NotificationKind.STAFF_CASE_REPLY,
                )
            )
        ).all()
        sent = await session.scalar(select(func.count()).where(NotificationDeliveryRecord.account_id == moderator.id))
    assert len(replies) == UNANSWERED_LIMIT + 2
    assert [reply.web_visible for reply in replies].count(True) == 1
    assert sent == 0

    # The bot posts every entry once in the case forum, and a note typed there is not posted back.
    forum = CaseForum(factory, permissions, actor=WorkerActor(worker_name="case-forum"))
    pending = await forum.pending(since=Instant.from_utc(2000, 1, 1), limit=100)
    case, conversation_id, thread = await CaseForum(factory, permissions, actor=staff).open_build(build.id)
    assert case.submission_id == submission_id
    assert {item.conversation_id for item in pending} == {conversation_id}
    assert thread is None
    assert await forum.attach(conversation_id, 333) == 333
    await forum.detach(333)
    assert await forum.attach(conversation_id, 111) == 111
    assert await forum.attach(conversation_id, 222) == 111
    first = pending[0].entry.id
    assert await forum.claim(first, 111)
    assert not await forum.claim(first, 111)
    await forum.delivered(first, 999)
    await conversations(staff).post(submission_id, EntryKind.NOTE, "Typed", forum_message=ForumMessage(111, 1000))
    left = await forum.pending(since=Instant.from_utc(2000, 1, 1), limit=100)
    assert [item.entry.id for item in left] == [item.entry.id for item in pending[1:]]
    assert await forum.submission_for_thread(111) == submission_id
    assert (await forum.staff())[1] == {700000000000000099}

    # The typed note follows its message; deleting the bot's copy of another entry keeps the entry.
    await CaseForum(factory, permissions, actor=staff).rewrite_note(1000, "Retyped")
    await forum.delete_notes([999])
    entries = (await conversations(staff).timeline(submission_id)).entries
    assert (entries[0].id, entries[-1].body) == (first, "Retyped")
    await forum.delete_notes([1000])
    assert (await conversations(staff).timeline(submission_id)).entries == entries[:-1]


async def test_submitter_withdraws_a_pending_build_without_a_rejection_notice(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    sessions = migrated_session_factory
    service, _, owner, build = await setup(sessions)
    assert build.id is not None
    factory = partial(SqlAlchemyUnitOfWork, sessions, TEST_WORKER)
    permissions = PermissionService(uow_factory=factory)

    def reviews(*, actor: Actor) -> SubmissionReviews:
        return SubmissionReviews(
            ViewerQueries(factory, permissions, actor=actor),
            AsyncMock(),
            factory,
            permissions,
            builds=AsyncMock(),
            actor=actor,
        )

    async with factory() as uow:
        vote_id = await uow.votes.get_or_create_build_submission_session(
            author_account_id=owner.account_id or 0,
            thresholds=Thresholds(3, -3),
            staff_review_at=Instant.now(),
            build_id=build.id,
            changes=[],
        )
        await uow.commit()
    async with sessions.begin() as session:
        identifier = await session.scalar(select(BuildSubmission.id).where(BuildSubmission.build_id == build.id))
        stranger = Account()
        session.add(stranger)
    assert identifier is not None

    with pytest.raises(NotFoundError):
        await reviews(actor=UserActor(account_id=stranger.id)).withdraw(identifier)
    result = await reviews(actor=owner).withdraw(identifier)

    assert result.submission.status == "cancelled"
    current = await service(actor=owner).get(build.id)
    assert current is not None
    assert current.submission_status is BuildStatus.REJECTED
    async with factory() as uow:
        vote = await uow.votes.get(vote_id)
    assert vote is not None
    assert vote.result is VoteSessionResult.CANCELLED
    with pytest.raises(SubmissionNotPendingError):
        await reviews(actor=owner).withdraw(identifier)


async def test_typed_credit_edit_undo_and_redo_preserve_identity_and_role(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    service, executor, actor, build = await setup(migrated_session_factory)
    assert build.id is not None
    async with migrated_session_factory.begin() as session:
        session.add(PermissionGrant(pattern=BUILD_SUBMISSION_EDIT.name, effect=1, subject_account_id=actor.account_id))
    credits = [
        Credit(who=ProviderIdentity(kind=CreditKind.DISCORD, name="Alex", username="alex_d", subject="123")),
        Credit(who=CreditedName("Alex"), role=CreditRole.LAYOUT),
    ]
    result = await executor(context=ActingContext.direct(actor)).execute(
        EditCommand(
            BUILD_EDIT,
            (Revision(EditTarget.build(build.id), build.revision),),
            EditValues.of({"credits": [credit.to_json() for credit in credits]}),
        )
    )
    assert result.receipt is not None
    edited = await service(actor=actor).get(build.id)
    assert edited is not None
    assert edited.credits == credits
    undone = await executor(context=ActingContext.direct(actor)).execute(result.receipt.undo(result.outcome.revisions))
    restored = await service(actor=actor).get(build.id)
    assert restored is not None
    assert restored.credits == []
    await executor(context=ActingContext.direct(actor)).execute(result.receipt.redo(undone.outcome.revisions))
    redone = await service(actor=actor).get(build.id)
    assert redone is not None
    assert redone.credits == credits


@pytest.mark.parametrize("contributor", [False, True])
async def test_finalize_edit_draft_once_or_retain_it_on_revision_conflict(
    migrated_session_factory: async_sessionmaker[AsyncSession], contributor: bool
) -> None:
    factory = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)
    builds, _, owner, build = await setup(migrated_session_factory)
    async with factory() as uow, uow.builds.editing(actor="review", source="test"):
        published = await uow.builds.get_for_update(build.id)
        assert published is not None
        published.submission_status = BuildStatus.APPROVED
        published.ai_generated = True
        await uow.commit()
    actor = owner
    async with migrated_session_factory.begin() as session:
        if contributor:
            account = Account()
            session.add(account)
            await session.flush()
            actor = UserActor(account_id=account.id)
        session.add(
            PermissionGrant(pattern=BUILD_SUBMISSION_CREATE.name, effect=1, subject_account_id=actor.account_id)
        )
    registry = CheckedInFormManifestRegistry()
    user_factory = acting_as(factory, ActingContext.direct(actor))
    permissions = PermissionService(uow_factory=user_factory)
    drafts = SubmissionDraftService(registry, permissions=permissions, uow_factory=user_factory, actor=actor)
    editor = BuildDraftEditor(drafts, builds(actor=actor), Forms(), permissions, user_factory, tags=Mock(), actor=actor)

    manifest = await registry.edit(locale="en")
    caps = frozenset(f.required_capability for f in manifest.fields_for("other") if f.required_capability)
    # Opening the editor saves nothing; saving keeps the opened draft's ID, and opening again resumes it.
    opened, saved = await editor.open(build.id, caps, "en")
    assert not saved
    draft = await editor.create(build.id, "other", caps, "en", draft_id=opened.snapshot.id)
    resumed, saved = await editor.open(build.id, caps, "en")
    assert saved
    assert draft.snapshot.id == resumed.snapshot.id == opened.snapshot.id
    assert draft.edit_source is not None
    # Only someone who may edit the build directly sees how to reach it on a server.
    assert ("server_ip" in draft.edit_source.answers) is not contributor
    assert all(credit["subject"] is None for credit in cast(list[dict], draft.edit_source.answers["credits"]))
    change = DraftChange(
        0,
        "web:browser",
        DraftChangeKey("change-title"),
        (
            FieldOperation(uuid4(), "display_name", FieldOperationKind.SET, "New name"),
            FieldOperation(uuid4(), "details_verified", FieldOperationKind.SET, value=True),
        ),
    )
    await drafts.apply_change(draft.snapshot.id, change, locale="en")
    # The preview shows the edited build without saving it.
    assert (await editor.preview(draft.snapshot.id)).display_name == "New name"
    unchanged = await builds(actor=actor).get(build.id)
    assert unchanged is not None
    assert unchanged.display_name is None
    result = await editor.finish(draft.snapshot.id, comment="Confirmed with the builder")
    assert await editor.finish(draft.snapshot.id) == result
    saved = await builds(actor=actor).get(build.id)
    assert saved is not None
    if contributor:
        assert result.review_vote_id is not None
        assert saved.display_name is None
        assert saved.ai_generated
        vote = await VoteService(uow_factory=factory, actor=actor).get_session(result.review_vote_id)
        assert vote is not None
        assert isinstance(vote.target, BuildEditVoteTarget)
        assert vote.target.comment == "Confirmed with the builder"
        assert actor.account_id is not None
        assert await builds(actor=WorkerActor(worker_name="events.core.vote_session.closed")).apply_reviewed_edit(
            vote.target, author_account_id=actor.account_id, vote_id=vote.id
        )
        revised = await builds(actor=actor).get(build.id)
        assert revised is not None
        assert revised.display_name == "New name"
        assert not revised.ai_generated
    else:
        assert result.review_vote_id is None
        assert saved.display_name == "New name"
        assert not saved.ai_generated
        stale = await editor.create(build.id, "other", caps, "en")
        async with factory() as uow, uow.builds.editing(actor="review", source="test"):
            published = await uow.builds.get_for_update(build.id)
            assert published is not None
            published.display_name = "Different name"
            await uow.commit()
        with pytest.raises(RevisionConflictError) as conflict:
            await editor.finish(stale.snapshot.id)
        assert conflict.value.public_context["changes"] == [
            {"field": "display_name", "before": "New name", "after": "Different name"},
        ]
        assert (await drafts.get_accessible(stale.snapshot.id)).snapshot == stale.snapshot
        described = DraftChange(
            stale.snapshot.revision,
            "web:browser",
            DraftChangeKey("change-description"),
            (FieldOperation(uuid4(), "description", FieldOperationKind.SET, "Faster"),),
        )
        changed = (await drafts.apply_change(stale.snapshot.id, described, locale="en")).draft
        rebased = await editor.rebase(stale.snapshot.id, changed.snapshot.revision)
        assert rebased.edit_source is not None
        assert rebased.edit_source.revision > saved.revision
        assert rebased.snapshot.answers["display_name"] == "Different name"
        assert rebased.snapshot.answers["description"] == "Faster"
        assert (await editor.finish(stale.snapshot.id)).review_vote_id is None


@pytest.mark.parametrize("reclassifier", [False, True])
async def test_edit_draft_moves_a_published_build_to_another_category(
    migrated_session_factory: async_sessionmaker[AsyncSession], reclassifier: bool
) -> None:
    factory = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)
    builds, _, actor, _ = await setup(migrated_session_factory)
    account_id = actor.require_account_id()
    door = Door(
        submitter_account_id=account_id,
        submission_status=BuildStatus.APPROVED,
        width=9,
        height=8,
        depth=7,
        door_width=3,
        door_height=4,
        normal_opening_time=12,
        credits=[Credit(who=CreditedName("Builder"))],
        version_spec_json=declared("Java 1.21.0"),
    )
    async with factory() as uow, uow.builds.editing(actor=account_id, source="test"):
        await uow.builds.save(door)
        await uow.commit()
    granted = [BUILD_SUBMISSION_CREATE, *([BUILD_SUBMISSION_EDIT, BUILD_SUBMISSION_RECLASSIFY] if reclassifier else [])]
    async with migrated_session_factory.begin() as session:
        session.add_all(PermissionGrant(pattern=p.name, effect=1, subject_account_id=account_id) for p in granted)
    registry = CheckedInFormManifestRegistry()
    user_factory = acting_as(factory, ActingContext.direct(actor))
    permissions = PermissionService(uow_factory=user_factory)
    drafts = SubmissionDraftService(registry, permissions=permissions, uow_factory=user_factory, actor=actor)
    editor = BuildDraftEditor(drafts, builds(actor=actor), Forms(), permissions, user_factory, tags=Mock(), actor=actor)
    manifest = await registry.edit(locale="en")
    caps = frozenset(f.required_capability for f in manifest.fields_for("door") if f.required_capability)
    draft = await editor.create(door.id, "door", caps, "en")
    opened = dict(draft.snapshot.answers)

    # Going to another category and back restores the build's own facts.
    entrance = await editor.change_category(draft.snapshot.id, "entrance", base_revision=0)
    assert (entrance.snapshot.answers["opening_width"], entrance.snapshot.answers["opening_height"]) == (3, 4)
    back = await editor.change_category(draft.snapshot.id, "door", base_revision=entrance.snapshot.revision)
    assert back.snapshot.answers == opened
    moved = await editor.change_category(draft.snapshot.id, "entrance", base_revision=back.snapshot.revision)
    renamed = DraftChange(
        moved.snapshot.revision,
        "web:browser",
        DraftChangeKey("change-title"),
        (FieldOperation(uuid4(), "display_name", FieldOperationKind.SET, "Hidden way in"),),
    )
    await drafts.apply_change(draft.snapshot.id, renamed, locale="en")
    assert (await editor.preview(draft.snapshot.id)).category is BuildKind.ENTRANCE
    stored = await drafts.get_accessible(draft.snapshot.id)
    async with migrated_session_factory.begin() as session:
        session.add(
            TagDefinition(
                stable_key="door_only",
                display_name="Door Only",
                normalized_name="door only",
                authority=TagAuthority.OFFICIAL,
                semantic_kind=TagSemanticKind.PATTERN,
                moderation_status=TagModerationStatus.APPROVED,
                value_type=TagValueType.NONE,
                applicabilities=[TagApplicability(build_kind="door")],
            )
        )
    # The record preview names both a moved edit and a new draft by the draft's category.
    for subject in (stored, replace(stored, edit_source=None)):
        async with factory() as uow:
            captured = await uow.record_previews.capture(subject, CandidateCache())
        assert "Entrance" in str(captured.catalogue_name)

    result = await editor.finish(draft.snapshot.id)
    if not reclassifier:
        assert result.review_vote_id is not None
        unchanged = await builds(actor=actor).get(door.id)
        assert isinstance(unchanged, Door)
        vote = await VoteService(uow_factory=factory, actor=actor).get_session(result.review_vote_id)
        assert vote is not None
        assert isinstance(vote.target, BuildEditVoteTarget)
        assert vote.target.patch["category"] == "entrance"
        assert await builds(actor=WorkerActor(worker_name="events.core.vote_session.closed")).apply_reviewed_edit(
            vote.target, author_account_id=account_id, vote_id=vote.id
        )
    else:
        assert result.review_vote_id is None
    saved = await builds(actor=actor).get(door.id)
    assert isinstance(saved, Entrance)
    assert (saved.door_width, saved.door_height, saved.dimensions) == (3, 4, (9, 8, 7))
    assert saved.display_name == "Hidden way in"
    assert saved.credits == door.credits
    assert saved.revision > door.revision


@pytest.mark.parametrize("with_media", [False, True])
async def test_file_only_edit_publishes_and_removes_reviewed_attachments(
    migrated_session_factory: async_sessionmaker[AsyncSession], tmp_path: Path, with_media: bool
) -> None:
    factory = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)
    builds, _, owner, build = await setup(migrated_session_factory)
    async with factory() as uow, uow.builds.editing(actor="review", source="test"):
        source_build = await uow.builds.get_for_update(build.id)
        assert source_build is not None
        source_build.submission_status = BuildStatus.APPROVED
        await uow.commit()
    async with migrated_session_factory.begin() as session:
        session.add(
            PermissionGrant(pattern=BUILD_SUBMISSION_CREATE.name, effect=1, subject_account_id=owner.account_id)
        )
    registry = CheckedInFormManifestRegistry()
    user_factory = acting_as(factory, ActingContext.direct(owner))
    permissions = PermissionService(uow_factory=user_factory)
    editor = BuildDraftEditor(
        SubmissionDraftService(registry, permissions=permissions, uow_factory=user_factory, actor=owner),
        builds(actor=owner),
        Forms(),
        permissions,
        user_factory,
        tags=Mock(),
        actor=owner,
    )
    manifest = await registry.edit(locale="en")
    caps = frozenset(f.required_capability for f in manifest.fields_for("other") if f.required_capability)
    draft = await editor.create(build.id, "other", caps, "en")
    objects = LocalArtifactStore(tmp_path)
    media = PublishedBuildMedia(factory, objects, public_base_url="https://example.test")
    uploaded = upload(draft_id=draft.snapshot.id)
    if with_media:
        async with factory() as uow:
            await enqueue_upload(uow, uploaded, MediaLimits())
            await uow.commit()
        async with factory() as uow:
            (claim,) = await uow.media_jobs.claim(limit=1)
            assert await uow.media_jobs.complete(claim, completed_artifacts(), MediaLimits())
            await uow.commit()
        draft = await editor.drafts.get_accessible(draft.snapshot.id)
        output, _ = completed_artifacts()
        await objects.put(output.object_key, b"normalized", content_type=output.content_type)
    storage = SchematicStorageService(objects, uow_factory=factory, actor=owner)
    data = gzip.compress(b"\x0a\x00\x00\x00")  # An empty NBT compound.
    digest = await storage.put_file(data, source_format=SchematicFormat.LITEMATIC)
    analysis = replace(make_analysis(sha256=digest), analysis_schema_version=ANALYSIS_SCHEMA_VERSION)
    open_schematics = partial(
        SchematicService,
        FakeSchematicAnalyzer(analysis),
        storage,
        FakeVersionResolver(),
        previews=AsyncMock(spec=SchematicPreviewService),
        permissions=permissions,
        poisoned=set(),
    )
    schematics = open_schematics(actor=owner)
    source = DraftSchematic(uuid4(), "edit.litematic", digest, len(data), DraftSchematicState.UPLOADING)
    async with factory() as uow:
        await uow.draft_schematics.register(draft, source, owner.require_account_id())
        await uow.draft_schematics.finish_upload(source.id, succeeded=True)
        await uow.draft_schematics.finish_analysis(source, IngestedSchematic(digest, analysis))
        await uow.commit()
    selection = EditFileSelection(
        schematic_policy=SchematicRightsPolicy(
            SubmissionSchematicVisibility.PUBLIC_DOWNLOAD, SubmissionSchematicLicense.CC0_1_0, rights_attested=True
        )
        if with_media
        else SchematicRightsPolicy(SubmissionSchematicVisibility.PUBLIC_VIEW, None, rights_attested=True)
    )
    launch = Launch((LaunchStep("update", 0, (1, 0, 2)),))
    for step in ("add", "launch", "remove"):
        base = draft.edit_source
        assert base is not None
        result = await editor.finish(draft.snapshot.id, files=selection)
        assert result.review_vote_id is not None
        vote = await VoteService(uow_factory=factory, actor=owner).get_session(result.review_vote_id)
        assert vote is not None
        assert isinstance(vote.target, BuildEditVoteTarget)
        attachments = await schematics.list_public_for_build(build.id)
        assert bool(attachments) == (step != "add")
        assert await schematics.public_overview(build.id) == (
            len(attachments),
            next((item for item in attachments if item.is_primary), None),
        )
        assert bool(await media.outputs(build.id)) == (with_media and step != "add")
        async with factory() as uow:
            assert source.id not in await uow.draft_schematics.cleanup_candidates(limit=20)
        assert await builds(actor=WorkerActor(worker_name="events.core.vote_session.closed")).apply_reviewed_edit(
            vote.target, author_account_id=owner.require_account_id(), vote_id=vote.id
        )
        revised = await builds(actor=owner).get(build.id)
        assert revised is not None
        assert revised.revision > base.revision
        if step != "remove":
            (published,) = await schematics.list_public_for_build(build.id)
            assert published.launches == ((launch,) if step == "launch" else ())
            if step == "launch":
                (queued,) = await storage.outdated_files(analysis.analyzer_version, limit=5)
                assert queued.launches == (launch,)
                worker = open_schematics(actor=WorkerActor(worker_name="test"))
                await worker.reanalyze_outdated(analysis.analyzer_version, limit=5)
            assert await storage.outdated_files(analysis.analyzer_version, limit=5) == ()
            assert (await schematics.public_view(build.id, published.id)) == data
            draft = await editor.create(build.id, "other", caps, "en")
            selection = (
                EditFileSelection(launches=(SchematicLaunchChange(published.id, (launch,)),))
                if step == "add"
                else EditFileSelection(
                    remove_schematics=(published.id,), remove_media=(uploaded.id,) if with_media else ()
                )
            )
            if with_media:
                (item,) = await media.outputs(build.id, upload_id=uploaded.id)
                assert await objects.get(item.object_key, max_bytes=item.byte_size) == b"normalized"
        else:
            assert not await media.outputs(build.id)
            with pytest.raises(SchematicNotFoundError):
                await schematics.public_view(build.id, selection.remove_schematics[0])


async def test_an_unsorted_original_is_processed_once_for_its_build_and_a_split(
    tmp_path: Path,
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    identity = uuid4()
    source = tmp_path / "source"
    source.write_bytes(b"png")
    factory = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)
    objects = LocalArtifactStore(tmp_path)
    attachments = AttachmentService(factory, objects)
    original = Original(identity, "b.png", "image/png", 3, hashlib.sha256(b"png").hexdigest())
    assert await attachments.retain(original, source)
    assert not await attachments.retain(original, source)
    await create_submission_draft(migrated_session_factory, status=DraftStatus.SUBMITTED)
    builds, _, owner, build = await setup(migrated_session_factory)
    actor = UserActor(account_id=owner.account_id, is_bot_owner=True)
    async with build_edit_session(migrated_session_factory) as session:
        await ensure_server_settings(session, [1])
        session.add(Message(id=100, guild_id=1, channel_id=2, author_id=3, content="Two doors"))
        await session.flush()
        session.add(BuildSourceMessage(build_id=build.id, message_id=100, position=0))
    async with factory() as uow, uow.builds.editing(actor="review", source="test"):
        published = await uow.builds.get_for_update(build.id)
        assert published is not None
        published.submission_status = BuildStatus.APPROVED
        published.source_submission_draft_id = DRAFT_ID
        published.extra_info = {
            "attachment_failures": [
                {"stage": "download", "attachment_id": str(identity), "filename": "b.png", "detail": "unclear"}
            ]
        }
        await uow.commit()
    user_factory = acting_as(factory, ActingContext.direct(actor))
    permissions = PermissionService(uow_factory=user_factory)
    registry = CheckedInFormManifestRegistry()
    drafts = SubmissionDraftService(registry, permissions=permissions, uow_factory=user_factory, actor=actor)
    editor = BuildDraftEditor(drafts, builds(actor=actor), Forms(), permissions, user_factory, tags=Mock(), actor=actor)
    jobs = MediaProcessingJobService(objects, uow_factory=factory, actor=TEST_WORKER.effective)
    assert await jobs.queue_originals() == 1
    assert await jobs.queue_originals() == 0
    assert await jobs.original_states([str(identity)]) == {str(identity): OriginalState.PROCESSING}
    (claim,) = await jobs.claim()
    assert claim.upload.source_object_key == original.object_key
    assert await jobs.complete(claim, completed_artifacts())
    assert await jobs.original_states([str(identity), "1"]) == {
        str(identity): OriginalState.READY,
        "1": OriginalState.FAILED,
    }
    published = await builds(actor=actor).get(build.id)
    assert published is not None
    manifest = await registry.current(locale="en")
    caps = frozenset(f.required_capability for f in manifest.fields_for("other") if f.required_capability)
    draft_id = uuid4()
    draft = await BuildSplits(builds(actor=actor), editor, drafts, jobs).start(
        build.id,
        published.revision,
        [SplitFile(build_id=build.id, attachment=str(identity))],
        draft_id=draft_id,
        capabilities=caps,
        locale="en",
    )
    assert draft.expires_at is None
    assert [(message.id, message.content) for message in draft.source_messages] == [(100, "Two doors")]
    assert [(job.upload.id, job.status) for job in await jobs.list_for_draft(draft_id)] == [
        (claim.upload.id, MediaJobStatus.COMPLETED)
    ]

    moderation = BuildModeration(user_factory, permissions, attachments, actor=actor)
    change = ReviewPatch(build_id=build.id, revision=published.revision, assign=[str(identity)])
    receipt = await moderation.review_batch(ReviewBatch(changes=[change]), builds(actor=actor))
    media = PublishedBuildMedia(factory, objects, public_base_url="https://example.test")
    assert [item.upload_id for item in await media.outputs(build.id)] == [claim.upload.id]
    await moderation.undo_reviews(receipt, builds(actor=actor))
    assert not await media.outputs(build.id)
    # The draft drops the file, yet the original and its processed copy stay for the reopened review.
    await jobs.discard(draft_id, claim.upload.id)
    await MediaStorageCleanup(jobs, objects, actor=TEST_WORKER.effective).process_batch()
    assert await attachments.read(str(identity), "b.png") == b"png"
    assert await jobs.original_states([str(identity)]) == {str(identity): OriginalState.READY}


async def test_deleting_the_source_message_withdraws_an_untouched_build(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    service, _, owner, _ = await setup(migrated_session_factory)
    factory = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)
    permissions = PermissionService(uow_factory=factory)
    sweep = SubmissionReviews(
        ViewerQueries(factory, permissions, actor=owner),
        edit_executor(factory, {})(actor=owner),
        factory,
        permissions,
        builds=service(actor=owner),
        actor=WorkerActor(worker_name="abandoned-submissions"),
    )
    builds = []
    for message_id in (1000, 2000):
        draft_id = uuid4()
        await create_submission_draft(migrated_session_factory, draft_id=draft_id, status=DraftStatus.SUBMITTED)
        async with migrated_session_factory.begin() as session:
            await session.execute(
                update(SubmissionDraft)
                .where(SubmissionDraft.id == draft_id)
                .values(inferred=True, origin=SubmissionOrigin.DISCORD)
            )
        build = OtherBuild(
            submitter_account_id=owner.require_account_id(),
            submission_status=BuildStatus.PENDING,
            source_submission_draft_id=draft_id,
            version_spec_json=declared("Java 1.21.0"),
            source_messages=tuple(
                MessageSnapshot(id=message_id + part, channel_id=1, guild_id=1, author_id=1, content="A build")
                for part in range(2)
            ),
        )
        async with factory() as uow, uow.builds.editing(actor=owner.require_account_id(), source="test"):
            await uow.builds.save(build)
            await uow.commit()
        builds.append(build)
    untouched, discussed = builds
    messages = MessageService(uow_factory=factory)

    # One remaining message still shows what was submitted.
    await messages.mark_many_deleted((1000, 2000, 2001))
    async with factory() as uow:
        await uow.conversations.append(
            Subject(discussed.id), NewEntry(kind=EntryKind.NOTE, from_staff=True, body="Where is the video?")
        )
        await uow.commit()
    assert await sweep.withdraw_abandoned() == 0

    await messages.mark_deleted(1001)
    assert await sweep.withdraw_abandoned() == 1
    async with migrated_session_factory() as session:
        rows = await session.execute(
            select(BuildSubmission.build_id, BuildSubmission.decision, Build.submission_status)
            .join(Build, Build.id == BuildSubmission.build_id)
            .where(BuildSubmission.build_id.in_((untouched.id, discussed.id)))
        )
        outcomes = {build_id: (decision, status) for build_id, decision, status in rows}
        kept = await session.scalar(select(BuildSubmission.id).where(BuildSubmission.build_id == discussed.id))
    assert outcomes == {
        untouched.id: ("cancelled", BuildStatus.REJECTED),
        discussed.id: ("pending", BuildStatus.PENDING),
    }
    assert kept is not None
    async with factory() as uow:
        detail = await uow.viewer.submission(kept, None)
    assert detail is not None
    assert detail.source_deleted
