"""Build receipts preserve audit history and fence every aggregate change."""

import math
from collections.abc import Callable
from decimal import Decimal
from functools import partial
from pathlib import Path
from typing import Literal, cast
from unittest.mock import AsyncMock
from uuid import uuid4

import anyio
import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from whenever import Instant

from squid.bootstrap.unit_of_work import SqlAlchemyUnitOfWork
from squid.config import EMBEDDING_DIMENSION
from squid.core.accounts.models import Account, AccountIdentity
from squid.core.actors import ActingContext, Actor, AnonymousActor, UserActor, WorkerActor
from squid.core.artifacts.infrastructure import LocalArtifactStore
from squid.core.auth.application.viewer import ViewerQueries
from squid.core.auth.infrastructure.viewer import PostgresViewerRepository
from squid.core.builds.application import BuildService
from squid.core.builds.application.category_edits import BUILD_CATEGORY_EDIT, BuildCategoryEdit
from squid.core.builds.application.edit_values import BuildState
from squid.core.builds.application.edits import (
    BUILD_EDIT,
    BUILD_STATUS_EDIT,
    BuildFieldsEdit,
    BuildStatusEdit,
    build_target,
)
from squid.core.builds.application.locks import BuildLockService, BuildLockTracker
from squid.core.builds.application.restrictions import RestrictionService
from squid.core.builds.application.tag_service import BuildTagService
from squid.core.builds.domain import BuildStatus, UnresolvedTags
from squid.core.builds.domain.credits import Credit, CreditKind, CreditRole
from squid.core.builds.errors import BuildEditValidationError, BuildNotFoundError
from squid.core.builds.form import CheckedInFormManifestRegistry
from squid.core.builds.history_models import BuildHistoryEntry
from squid.core.builds.models import Build, Door, Entrance, Extender, OtherBuild
from squid.core.cache import TtlCache
from squid.core.edits.application import EditExecutor
from squid.core.edits.domain import EditCommand, EditResult, EditValues, LatestRevision, Revision, RevisionConflictError
from squid.core.errors import AuthorizationError, NotFoundError, ValidationError
from squid.core.events import DomainEvent
from squid.core.media.application.build_media import PublishedBuildMedia
from squid.core.media.domain import MediaLimits
from squid.core.pagination import FIRST_PAGE
from squid.core.permissions.application.services import PermissionService
from squid.core.permissions.domain.catalogue import (
    BUILD_SUBMISSION_CREATE,
    BUILD_SUBMISSION_EDIT,
    BUILD_SUBMISSION_RECLASSIFY,
)
from squid.core.permissions.models import PermissionGrant
from squid.core.schematics.application import IngestedSchematic, SchematicPreviewService
from squid.core.schematics.application.attachments import SchematicPublication, SchematicSharing, StoredSchematic
from squid.core.schematics.application.services import SchematicService
from squid.core.schematics.application.storage import SchematicStorageService
from squid.core.schematics.domain.models import SchematicFormat, SchematicLicense, SchematicVisibility
from squid.core.schematics.errors import SchematicNotFoundError
from squid.core.submissions.application.build_drafts import BuildDraftEditor
from squid.core.submissions.application.decisions import SubmissionReviews
from squid.core.submissions.application.drafts import SubmissionDraftService
from squid.core.submissions.application.reviews import SubmissionChange
from squid.core.submissions.domain import DraftChange, DraftChangeKey, FieldOperation, FieldOperationKind
from squid.core.submissions.domain.build_edit import EditFileSelection, SchematicSharingChange
from squid.core.submissions.domain.finalization import (
    SchematicRightsPolicy,
    SubmissionSchematicLicense,
    SubmissionSchematicVisibility,
)
from squid.core.submissions.domain.schematics import DraftSchematic, DraftSchematicState
from squid.core.submissions.errors import SubmissionNotPendingError
from squid.core.submissions.models.reviews import BuildSubmission
from squid.core.tags.domain import TagAuthority, TagModerationStatus, TagValueType
from squid.core.versions.application import VersionService
from squid.core.voting.application.services import VoteService
from squid.core.voting.domain import BuildEditVoteTarget, VoteChoice, VoteKind, Voter, VoteSessionResult
from squid.core.voting.models import VoteSession
from squid.worker.events import ApplyBuildVoteOutcomeHandler
from tests.integration.media.test_jobs_repository import completed_artifacts, enqueue_upload, upload
from tests.support.build_edits import build_edit_session
from tests.support.database import TEST_WORKER, acting_as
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
            VersionService(uow_factory=factory, actor=actor),
            BuildTagService(uow_factory=factory, restrictions=TtlCache(ttl_seconds=math.inf)),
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
        versions=["Java 1.21.0"],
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
    account_id = await seed_account_and_version(sessions)
    actor = UserActor(account_id=account_id)
    edits = EditExecutor(
        acting_as(factory, ActingContext.direct(actor)),
        {BUILD_CATEGORY_EDIT: BuildCategoryEdit(PermissionService(uow_factory=factory))},
    )
    door = Door(
        submitter_account_id=account_id,
        submission_status=BuildStatus.APPROVED,
        width=9,
        door_width=3,
        door_height=4,
        normal_opening_time=12,
        credits=[Credit(name="Builder")],
        versions=["Java 1.21.0"],
        display_name="Example",
    )
    async with factory() as uow, uow.builds.editing(actor=account_id, source="test"):
        await uow.builds.save(door)
        await uow.commit()

    target = build_target(door.id)
    request = EditValues.of({"category": "Extender", "extender": {"extension_length": 5}})
    command = EditCommand(BUILD_CATEGORY_EDIT, (Revision(target, door.revision),), request)
    with pytest.raises(AuthorizationError):
        await edits.execute(command)

    async with sessions.begin() as session:
        session.add(PermissionGrant(pattern=BUILD_SUBMISSION_RECLASSIFY.name, effect=1, subject_account_id=account_id))

    result = await edits.execute(command)
    assert result.outcome.final
    assert (await edits.execute(command)).replayed
    assert result.outcome.revisions == (Revision(target, door.revision + 1),)
    with pytest.raises(RevisionConflictError):
        await edits.execute(EditCommand(BUILD_CATEGORY_EDIT, command.expected, request))
    async with factory() as uow:
        extender = await uow.builds.get(door.id)
        assert isinstance(extender, Extender)
        assert extender.extension_length == 5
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


async def test_reclassifying_an_entrance_preserves_shared_measurements(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    sessions = migrated_session_factory
    factory = partial(SqlAlchemyUnitOfWork, sessions, TEST_WORKER)
    account_id = await seed_account_and_version(sessions)
    entrance = Entrance(
        submitter_account_id=account_id,
        door_height=4,
        visible_closing_time=8,
        opening_reset_time=11,
        closing_reset_time=12,
    )
    async with factory() as uow, uow.builds.editing(actor=account_id, source="test"):
        await uow.builds.save(entrance)
        await uow.commit()
    async with sessions.begin() as session:
        session.add(PermissionGrant(pattern=BUILD_SUBMISSION_RECLASSIFY.name, effect=1, subject_account_id=account_id))
    edits = EditExecutor(
        acting_as(factory, ActingContext.direct(UserActor(account_id=account_id))),
        {BUILD_CATEGORY_EDIT: BuildCategoryEdit(PermissionService(uow_factory=factory))},
    )
    target = build_target(entrance.id)
    revision = Revision(target, entrance.revision)
    for category, expected_type in (("Door", Door), ("Entrance", Entrance)):
        request = EditValues.of({"category": category})
        result = await edits.execute(EditCommand(BUILD_CATEGORY_EDIT, (revision,), request))
        (revision,) = result.outcome.revisions
        async with factory() as uow:
            build = await uow.builds.get(entrance.id)
            assert type(build) is expected_type
            assert isinstance(build, Entrance)
            assert build.category.value == category
            assert (build.door_height, build.visible_closing_time) == (4, 8)
            assert (build.opening_reset_time, build.closing_reset_time) == (11, 12)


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
        session.add(identity)
    async with factory() as uow, uow.builds.editing(actor=owner.require_account_id(), source="test"):
        credited = await uow.builds.get_for_update(build.id)
        assert credited is not None
        credited.credits = [Credit(name="Creator", kind=CreditKind.DISCORD, subject="123")]
        await uow.builds.save(credited)
        await uow.commit()
    await service(actor=WorkerActor(worker_name="events.core.vote_session.closed")).approve(build.id, source="test")
    actor = UserActor(account_id=creator.id)
    current = await service(actor=AnonymousActor()).get(build.id)
    assert current is not None
    assert current.is_maintainer(actor.account_id)
    target = build_target(build.id)

    with pytest.raises(AuthorizationError):
        await executor(context=ActingContext.direct(owner)).execute(
            EditCommand(BUILD_EDIT, (LatestRevision(target),), EditValues.of({"credits": []}))
        )

    command = EditCommand(
        BUILD_EDIT,
        (Revision(target, current.revision),),
        EditValues.of({"dimensions": [1, 2, 3], "description": "reviewed", "comment": " Remeasured in game "}),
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
        assert submission.content["patch"] == {"dimensions": [1, 2, 3], "description": "reviewed"}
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
            (LatestRevision(build_target(build.id)) if latest else Revision(build_target(build.id), build.revision),),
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
    assert UnresolvedTags.read(current.extra_info).restriction_names() == ("Previously unknown restriction",)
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


async def test_unofficial_component_restriction_round_trips_through_build_edits(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with migrated_session_factory.begin() as session:
        tag_id = await session.scalar(
            text("""
            INSERT INTO tag_definitions (
                stable_key, display_name, normalized_name, authority, semantic_kind, restriction_type,
                value_type, render_template, moderation_status
            ) VALUES ('cracked', 'Cracked', 'cracked', 'user', 'restriction', 'component', 'none', '{name}', 'approved')
            RETURNING id
        """)
        )
        await session.execute(
            text("INSERT INTO tag_applicabilities (tag_id, build_kind) VALUES (:id, 'Other')"), {"id": tag_id}
        )
    service, executor, actor, build = await setup(migrated_session_factory)
    assert build.id is not None
    target = LatestRevision(build_target(build.id))
    for names in (["Cracked"], []):
        await executor(context=ActingContext.direct(actor)).execute(
            EditCommand(BUILD_EDIT, (target,), EditValues.of({"component_restrictions": names}))
        )
        current = await service(actor=actor).get(build.id)
        assert current is not None
        assert current.component_restrictions == names
        assert not UnresolvedTags.read(current.extra_info).restrictions
        assert [assignment.definition.authority for assignment in current.tags] == (
            [TagAuthority.USER] if names else []
        )


async def test_competing_build_edits_and_unrelated_child_write_fence_undo(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    sessions = migrated_session_factory
    service, executor, actor, build = await setup(sessions)
    assert build.id is not None
    expected = (Revision(build_target(build.id), build.revision),)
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
            saved.receipt.undo((Revision(build_target(build.id), current.revision),))
        )


async def test_preparation_does_not_lock_the_build_and_rechecks_after_another_commit(
    monkeypatch: pytest.MonkeyPatch,
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    entered = anyio.Event()
    resume = anyio.Event()

    sessions = migrated_session_factory
    service, executor, actor, build = await setup(sessions)
    prepare = BuildService.prepare_edit

    async def pause(self: BuildService, build: Build, state: BuildState, *, suggestion: bool = False) -> Build:
        result = await prepare(self, build, state, suggestion=suggestion)
        entered.set()
        await resume.wait()
        return result

    monkeypatch.setattr(BuildService, "prepare_edit", pause)
    assert build.id is not None
    conflicted: list[RevisionConflictError] = []

    async def edit() -> None:
        try:
            await executor(context=ActingContext.direct(actor)).execute(
                EditCommand(
                    BUILD_EDIT,
                    (Revision(build_target(build.id or 0), build.revision),),
                    EditValues.of({"description": "stale"}),
                )
            )
        except RevisionConflictError as error:
            conflicted.append(error)

    with anyio.fail_after(10):
        async with anyio.create_task_group() as group:
            group.start_soon(edit)
            await entered.wait()
            async with (
                SqlAlchemyUnitOfWork(sessions, TEST_WORKER) as uow,
                uow.builds.editing(actor=actor.account_id or 0, source="test"),
            ):
                current = await uow.builds.get_for_update(build.id)
                assert current is not None
                current.description = "newer"
                await uow.builds.save(current)
                await uow.commit()
            resume.set()
    assert len(conflicted) == 1
    current = await service(actor=actor).get(build.id)
    assert current is not None
    assert current.description == "newer"


async def test_submission_decision_returns_the_reviewed_facts_and_feedback(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    sessions = migrated_session_factory
    _, _, owner, build = await setup(sessions)
    factory = partial(SqlAlchemyUnitOfWork, sessions, TEST_WORKER)
    permissions = PermissionService(uow_factory=factory)
    views = ViewerQueries(factory, permissions, actor=owner)

    def reviews(*, context: ActingContext) -> SubmissionReviews:
        return SubmissionReviews(
            ViewerQueries(factory, permissions, actor=context.effective),
            EditExecutor(acting_as(factory, context), {BUILD_STATUS_EDIT: BuildStatusEdit(permissions)}),
            factory,
            permissions,
            builds=AsyncMock(),
            actor=context.effective,
        )

    async with sessions() as session:
        identifier = await session.scalar(select(BuildSubmission.id).where(BuildSubmission.build_id == build.id))
    assert identifier is not None
    async with factory() as uow:
        vote_id = await uow.votes.create_build_session(
            author_account_id=owner.require_account_id(),
            pass_threshold=3,
            fail_threshold=-3,
            build_id=build.id,
            changes=[],
        )
        await uow.commit()
    moderator = ActingContext.direct(UserActor(account_id=owner.account_id, is_bot_owner=True))
    result = await reviews(context=moderator).decide(
        identifier, build.revision, "reject", "Show the reset cycle.", uuid4()
    )
    assert result.submission.status == "rejected"
    async with factory() as uow:
        vote = await uow.votes.get(vote_id)
    assert vote is not None
    assert (vote.result, vote.decided_by_staff) == (VoteSessionResult.DENIED, True)
    assert result.review_revision == build.revision
    assert result.reviewed_facts["description"] == "original"
    assert (await views.submission(identifier)).feedback == "Show the reset cycle."
    with pytest.raises(RevisionConflictError):
        await reviews(context=moderator).decide(identifier, build.revision, "approve", None, uuid4())


@pytest.mark.parametrize("decision", ["approve", "reject"])
async def test_staff_decide_a_proposed_edit_without_waiting_for_its_vote(
    migrated_session_factory: async_sessionmaker[AsyncSession], decision: Literal["approve", "reject"]
) -> None:
    factory = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)
    service, executor, owner, build = await setup(migrated_session_factory)
    async with migrated_session_factory.begin() as session:
        creator = Account()
        session.add(creator)
        await session.flush()
        identity = AccountIdentity.discord(123)
        identity.account_id = creator.id
        session.add(identity)
    async with factory() as uow, uow.builds.editing(actor=owner.require_account_id(), source="test"):
        credited = await uow.builds.get_for_update(build.id)
        assert credited is not None
        credited.credits = [Credit(name="Creator", kind=CreditKind.DISCORD, subject="123")]
        await uow.builds.save(credited)
        await uow.commit()
    await service(actor=WorkerActor(worker_name="events.core.vote_session.closed")).approve(build.id, source="test")
    current = await service(actor=AnonymousActor()).get(build.id)
    assert current is not None
    proposal = await executor(context=ActingContext.direct(UserActor(account_id=creator.id))).execute(
        EditCommand(
            BUILD_EDIT,
            (Revision(build_target(build.id), current.revision),),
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
    result = await reviews.decide(submission_id, current.revision, decision, "Show the reset.", uuid4())

    updated = await service(actor=AnonymousActor()).get(build.id)
    assert updated is not None
    vote = await VoteService(uow_factory=factory, actor=AnonymousActor()).get_session(vote_id)
    assert vote is not None
    if decision == "approve":
        assert (result.submission.status, result.submission.decided_revision) == ("approved", updated.revision)
        assert updated.dimensions == (1, 2, 3)
        assert vote.result is VoteSessionResult.APPROVED
    else:
        assert (result.submission.status, result.feedback) == ("rejected", "Show the reset.")
        assert updated.revision == current.revision
        assert vote.result is VoteSessionResult.DENIED
    assert vote.decided_by_staff
    assert (result.can_approve, result.can_reject) == (False, False)
    with pytest.raises(SubmissionNotPendingError):
        await reviews.decide(submission_id, current.revision, decision, None, uuid4())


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
        vote_id = await uow.votes.create_build_session(
            author_account_id=owner.account_id or 0,
            pass_threshold=3,
            fail_threshold=-3,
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


async def test_submitter_withdraws_a_pending_edit_by_cancelling_its_vote(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    sessions = migrated_session_factory
    _, _, owner, build = await setup(sessions)
    assert build.id is not None
    factory = partial(SqlAlchemyUnitOfWork, sessions, TEST_WORKER)
    permissions = PermissionService(uow_factory=factory)
    reviews = SubmissionReviews(
        ViewerQueries(factory, permissions, actor=owner),
        AsyncMock(),
        factory,
        permissions,
        builds=AsyncMock(),
        actor=owner,
    )
    identifier = uuid4()
    async with factory() as uow:
        vote_id = await uow.votes.create_build_edit_session(
            author_account_id=owner.account_id or 0,
            pass_threshold=3,
            fail_threshold=-3,
            target=BuildEditVoteTarget(build.id, build.revision, {"description": "new"}, (), submission_id=identifier),
            submitter_account_id=owner.account_id or 0,
        )
        await uow.commit()

    result = await reviews.withdraw(identifier)

    assert (result.submission.kind, result.submission.status) == ("edit", "cancelled")
    async with factory() as uow:
        vote = await uow.votes.get(vote_id)
    assert vote is not None
    assert vote.result is VoteSessionResult.CANCELLED


@pytest.mark.parametrize("edit", [False, True], ids=["build", "edit-vote"])
async def test_withdrawal_waits_for_review_target_before_locking_submission(
    migrated_session_factory: async_sessionmaker[AsyncSession], edit: bool
) -> None:
    sessions = migrated_session_factory
    _, _, owner, build = await setup(sessions)
    factory = partial(SqlAlchemyUnitOfWork, sessions, TEST_WORKER)
    permissions = PermissionService(uow_factory=factory)
    reviews = SubmissionReviews(
        ViewerQueries(factory, permissions, actor=owner),
        AsyncMock(),
        factory,
        permissions,
        builds=AsyncMock(),
        actor=owner,
    )
    async with sessions() as session:
        submission_id = await session.scalar(select(BuildSubmission.id).where(BuildSubmission.build_id == build.id))
    assert submission_id is not None
    target = select(Build.id).where(Build.id == build.id)
    if edit:
        submission_id = uuid4()
        async with factory() as uow:
            vote_id = await uow.votes.create_build_edit_session(
                author_account_id=owner.require_account_id(),
                pass_threshold=3,
                fail_threshold=-3,
                target=BuildEditVoteTarget(
                    build.id, build.revision, {"description": "new"}, (), submission_id=submission_id
                ),
                submitter_account_id=owner.require_account_id(),
            )
            await uow.commit()
        target = select(VoteSession.id).where(VoteSession.id == vote_id)

    with anyio.fail_after(10):
        async with anyio.create_task_group() as group, sessions.begin() as moderator:
            await moderator.scalar(target.with_for_update())
            pid = await moderator.scalar(text("SELECT pg_backend_pid()"))
            group.start_soon(reviews.withdraw, submission_id)
            waiting = text("SELECT EXISTS (SELECT FROM pg_stat_activity WHERE :pid = ANY(pg_blocking_pids(pid)))")
            while True:
                async with sessions() as observer:
                    if await observer.scalar(waiting, {"pid": pid}):
                        break
                await anyio.sleep(0.01)
            # Moderation can now update its submission while withdrawal waits for the target.
            assert (
                await moderator.scalar(
                    select(BuildSubmission.id).where(BuildSubmission.id == submission_id).with_for_update(nowait=True)
                )
                == submission_id
            )


async def test_review_undo_redo_preserves_history_and_rejects_stale_decisions(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    sessions = migrated_session_factory
    service, _, actor, build = await setup(sessions)
    assert build.id is not None
    permissions = AsyncMock(spec=PermissionService)
    permissions.require.return_value = None
    executor = EditExecutor(
        acting_as(partial(SqlAlchemyUnitOfWork, sessions, TEST_WORKER), ActingContext.direct(actor)),
        {BUILD_STATUS_EDIT: BuildStatusEdit(permissions)},
    )
    command = EditCommand(
        BUILD_STATUS_EDIT,
        (Revision(build_target(build.id), build.revision),),
        EditValues.of({"submission_status": BuildStatus.APPROVED}),
    )
    result = await executor.execute(command)
    assert result.receipt is not None
    current = await service(actor=actor).get(build.id)
    assert current is not None
    assert current.submission_status is BuildStatus.APPROVED
    with pytest.raises(RevisionConflictError):
        await executor.execute(
            EditCommand(BUILD_STATUS_EDIT, command.expected, EditValues.of({"submission_status": BuildStatus.REJECTED}))
        )
    undone = await executor.execute(result.receipt.undo(result.outcome.revisions))
    current = await service(actor=actor).get(build.id)
    assert current is not None
    assert current.submission_status is BuildStatus.PENDING
    await executor.execute(result.receipt.redo(undone.outcome.revisions))
    current = await service(actor=actor).get(build.id)
    assert current is not None
    assert current.submission_status is BuildStatus.APPROVED
    async with sessions() as session:
        entries = list(
            (await session.scalars(select(BuildHistoryEntry).where(BuildHistoryEntry.build_id == build.id))).all()
        )
        assert len(entries) == 4


async def test_typed_credit_edit_undo_and_redo_preserve_identity_and_role(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    service, executor, actor, build = await setup(migrated_session_factory)
    assert build.id is not None
    async with migrated_session_factory.begin() as session:
        session.add(PermissionGrant(pattern=BUILD_SUBMISSION_EDIT.name, effect=1, subject_account_id=actor.account_id))
    credits = [
        Credit(name="Alex", kind=CreditKind.DISCORD, subject="123", username="alex_d"),
        Credit(name="Alex", role=CreditRole.LAYOUT),
    ]
    result = await executor(context=ActingContext.direct(actor)).execute(
        EditCommand(
            BUILD_EDIT,
            (Revision(build_target(build.id), build.revision),),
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


async def test_submitter_can_edit_showcase_tags_and_description_after_confirmation(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    sessions = migrated_session_factory
    service, executor, actor, build = await setup(sessions)
    assert build.id is not None
    assert actor.account_id is not None
    async with partial(SqlAlchemyUnitOfWork, sessions, TEST_WORKER)() as uow:
        tag = await uow.tags.create_showcase(
            stable_key="compact",
            display_name="Compact",
            normalized_name="compact",
            value_type=TagValueType.NONE,
            query_name=None,
            created_by_account_id=actor.account_id,
        )
        await uow.tags.set_status(tag.id, TagModerationStatus.APPROVED)
        speed = await uow.tags.create_showcase(
            stable_key="speed",
            display_name="Speed",
            normalized_name="speed",
            value_type=TagValueType.NUMERIC,
            query_name=None,
            created_by_account_id=actor.account_id,
        )
        await uow.tags.set_status(speed.id, TagModerationStatus.APPROVED)
        await uow.commit()
    build = await service(actor=WorkerActor(worker_name="events.core.vote_session.closed")).approve(
        build.id, source="test"
    )

    tagged = await executor(context=ActingContext.direct(actor)).execute(
        EditCommand(
            BUILD_EDIT,
            (Revision(build_target(build.id), build.revision),),
            EditValues.of({"showcase_tags": [{"key": "compact"}, {"key": "speed", "value": "1.5"}]}),
        )
    )
    assert tagged.receipt is not None
    # Changing only a value is still a showcase-only edit.
    revalued = await executor(context=ActingContext.direct(actor)).execute(
        EditCommand(
            BUILD_EDIT,
            tagged.outcome.revisions,
            EditValues.of({"showcase_tags": [{"key": "compact"}, {"key": "speed", "value": "2"}]}),
        )
    )
    assert revalued.receipt is not None
    current = await service(actor=AnonymousActor()).get(build.id)
    assert current is not None
    assert {tag.definition.stable_key: tag.value for tag in current.tags} == {"compact": None, "speed": Decimal(2)}
    reverted = await executor(context=ActingContext.direct(actor)).execute(
        revalued.receipt.undo(revalued.outcome.revisions)
    )
    current = await service(actor=AnonymousActor()).get(build.id)
    assert current is not None
    assert {tag.definition.stable_key: tag.value for tag in current.tags} == {"compact": None, "speed": Decimal("1.5")}
    assert reverted.receipt is not None
    # Undo replays every field, which still changes only the tags.
    undone = await executor(context=ActingContext.direct(actor)).execute(
        tagged.receipt.undo(reverted.outcome.revisions)
    )
    current = await service(actor=AnonymousActor()).get(build.id)
    assert current is not None
    assert current.tags == []

    edited = await executor(context=ActingContext.direct(actor)).execute(
        EditCommand(
            BUILD_EDIT,
            (Revision(build_target(build.id), undone.outcome.revisions[0].value),),
            EditValues.of({"showcase_tags": [{"key": "compact"}], "description": "edited"}),
        )
    )
    assert edited.outcome.review_vote_id is None
    assert edited.outcome.changed


async def test_build_events_and_vector_share_the_content_transaction(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    sessions = migrated_session_factory
    _, _, actor, build = await setup(sessions)
    factory = partial(SqlAlchemyUnitOfWork, sessions, TEST_WORKER)
    vector = [1.0] * EMBEDDING_DIMENSION
    async with factory() as uow:
        assert await uow.build_vectors.fill_missing(build.id, build.revision, vector)
        await uow.commit()

    async with factory() as uow, uow.builds.editing(actor=actor.require_account_id(), source="test"):
        draft = await uow.builds.get(build.id)
        assert draft is not None
        draft.description = "rolled back"
        await uow.builds.save(draft)

    async with factory() as uow, uow.builds.editing(actor=actor.require_account_id(), source="test"):
        current = await uow.builds.get(build.id)
        assert current is not None
        assert not await uow.build_vectors.needs_vector(build.id)
        current.description = "committed"
        await uow.builds.save(current)
        await uow.commit()

    async with factory() as uow:
        assert not await uow.build_vectors.fill_missing(build.id, build.revision, vector)
        deliveries = await uow.domain_events.claim(consumer="build_embeddings", limit=10)
        assert sorted(item.event.event_type for item in deliveries) == [
            "build.edited",
            "build.review_requested",
            "build.submitted",
        ]
        edited = next(item.event for item in deliveries if item.event.event_type == "build.edited")
        assert edited.payload == {"revision": current.revision}
        saved = await uow.builds.get(build.id)
        assert saved is not None
        assert await uow.build_vectors.needs_vector(build.id)
        assert await uow.build_vectors.fill_missing(build.id, saved.revision, vector)
        assert not await uow.build_vectors.fill_missing(build.id, saved.revision, vector)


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
    permissions = PermissionService(uow_factory=factory)
    drafts = partial(SubmissionDraftService, registry, permissions=permissions, uow_factory=factory)

    def editor(*, actor: Actor) -> BuildDraftEditor:
        return BuildDraftEditor(
            drafts(actor=actor),
            builds(actor=actor),
            Forms(),
            permissions,
            factory,
            actor=actor,
        )

    manifest = await registry.edit(locale="en")
    caps = frozenset(f.required_capability for f in manifest.fields_for("other") if f.required_capability)
    draft = await editor(actor=actor).create(build.id, "other", caps, "en")
    resumed = await editor(actor=actor).create(build.id, "other", caps, "en")
    assert resumed.snapshot.id == draft.snapshot.id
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
    await drafts(actor=actor).apply_change(draft.snapshot.id, change, locale="en")
    result = await editor(actor=actor).finish(draft.snapshot.id, "en", comment="Confirmed with the builder")
    assert await editor(actor=actor).finish(draft.snapshot.id, "en") == result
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
        stale = await editor(actor=actor).create(build.id, "other", caps, "en")
        async with factory() as uow, uow.builds.editing(actor="review", source="test"):
            published = await uow.builds.get_for_update(build.id)
            assert published is not None
            published.display_name = "Different name"
            await uow.commit()
        with pytest.raises(RevisionConflictError) as conflict:
            await editor(actor=actor).finish(stale.snapshot.id, "en")
        assert conflict.value.public_context["changes"] == [
            {"field": "display_name", "before": "New name", "after": "Different name"},
        ]
        assert (await drafts(actor=actor).get_accessible(stale.snapshot.id)).snapshot == stale.snapshot
        described = DraftChange(
            stale.snapshot.revision,
            "web:browser",
            DraftChangeKey("change-description"),
            (FieldOperation(uuid4(), "description", FieldOperationKind.SET, "Faster"),),
        )
        changed = (await drafts(actor=actor).apply_change(stale.snapshot.id, described, locale="en")).draft
        rebased = await editor(actor=actor).rebase(stale.snapshot.id, changed.snapshot.revision)
        assert rebased.edit_source is not None
        assert rebased.edit_source.revision > saved.revision
        assert rebased.snapshot.answers["display_name"] == "Different name"
        assert rebased.snapshot.answers["description"] == "Faster"
        assert (await editor(actor=actor).finish(stale.snapshot.id, "en")).review_vote_id is None


async def test_iteration_starts_an_independent_prefilled_draft(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    factory = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)
    builds, _, owner, build = await setup(migrated_session_factory)
    registry = CheckedInFormManifestRegistry()
    permissions = PermissionService(uow_factory=factory)
    drafts = SubmissionDraftService(registry, permissions=permissions, uow_factory=factory, actor=owner)
    editor = BuildDraftEditor(drafts, builds(actor=owner), Forms(), permissions, factory, actor=owner)
    manifest = await registry.current(locale="en")
    caps = frozenset(f.required_capability for f in manifest.fields_for("other") if f.required_capability)
    async with migrated_session_factory.begin() as session:
        session.add(
            PermissionGrant(pattern=BUILD_SUBMISSION_CREATE.name, effect=1, subject_account_id=owner.account_id)
        )
    with pytest.raises(BuildNotFoundError):
        await editor.create(build.id, "other", caps, "en", iteration_note="Moved the reset circuit.")
    async with factory() as uow, uow.builds.editing(actor="review", source="test"):
        parent = await uow.builds.get_for_update(build.id)
        assert parent is not None
        parent.submission_status = BuildStatus.APPROVED
        parent.width = 7
        parent.server_address = "private.example"
        parent.completion_time = "2024"
        await uow.commit()
    draft = await editor.create(build.id, "other", caps, "en", iteration_note="Moved the reset circuit.")
    async with factory() as uow, uow.builds.editing(actor="review", source="test"):
        parent = await uow.builds.get_for_update(build.id)
        assert parent is not None
        parent.width = 6
        await uow.commit()
    saved = await drafts.get_accessible(draft.snapshot.id)
    assert saved.edit_source is None
    assert saved.predecessor_id == build.id
    assert saved.iteration_note == "Moved the reset circuit."
    assert saved.snapshot.answers["capture_width"] == 7
    assert {"server_ip", "completion", "links"}.isdisjoint(saved.snapshot.answers)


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
    permissions = PermissionService(uow_factory=factory)
    editor = BuildDraftEditor(
        SubmissionDraftService(registry, permissions=permissions, uow_factory=factory, actor=owner),
        builds(actor=owner),
        Forms(),
        permissions,
        factory,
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
    schematics = SchematicService(
        FakeSchematicAnalyzer(),
        storage,
        FakeVersionResolver(),
        previews=AsyncMock(spec=SchematicPreviewService),
        permissions=permissions,
        poisoned=set(),
        actor=owner,
    )
    digest = await storage.put_file(b"schematic bytes", source_format=SchematicFormat.LITEMATIC)
    source = DraftSchematic(uuid4(), "edit.litematic", digest, len(b"schematic bytes"), DraftSchematicState.UPLOADING)
    async with factory() as uow:
        await uow.draft_schematics.register(draft, source, owner.require_account_id())
        await uow.draft_schematics.finish_upload(source.id, succeeded=True)
        await uow.draft_schematics.finish_analysis(source, IngestedSchematic(digest, make_analysis(sha256=digest)))
        await uow.commit()
    selection = EditFileSelection(
        schematic_policy=SchematicRightsPolicy(
            SubmissionSchematicVisibility.PUBLIC_DOWNLOAD, SubmissionSchematicLicense.CC0_1_0, rights_attested=True
        )
    )
    for removing in (False, True):
        base = draft.edit_source
        assert base is not None
        result = await editor.finish(draft.snapshot.id, "en", files=selection)
        assert result.review_vote_id is not None
        vote = await VoteService(uow_factory=factory, actor=owner).get_session(result.review_vote_id)
        assert vote is not None
        assert isinstance(vote.target, BuildEditVoteTarget)
        attachments = await schematics.list_public_for_build(build.id)
        assert bool(attachments) == removing
        assert await schematics.public_overview(build.id) == (
            len(attachments),
            next((item for item in attachments if item.is_primary), None),
        )
        assert bool(await media.outputs(build.id)) == (with_media and removing)
        async with factory() as uow:
            assert source.id not in await uow.draft_schematics.cleanup_candidates(limit=20)
        assert await builds(actor=WorkerActor(worker_name="events.core.vote_session.closed")).apply_reviewed_edit(
            vote.target, author_account_id=owner.require_account_id(), vote_id=vote.id
        )
        revised = await builds(actor=owner).get(build.id)
        assert revised is not None
        assert revised.revision > base.revision
        if not removing:
            (published,) = await schematics.list_public_for_build(build.id)
            assert (await schematics.public_download(build.id, published.id)).content == b"schematic bytes"
            draft = await editor.create(build.id, "other", caps, "en")
            selection = EditFileSelection(
                remove_schematics=(published.id,), remove_media=(uploaded.id,) if with_media else ()
            )
            if with_media:
                (item,) = await media.outputs(build.id, upload_id=uploaded.id)
                assert await objects.get(item.object_key, max_bytes=item.byte_size) == b"normalized"
        else:
            assert not await media.outputs(build.id)
            with pytest.raises(SchematicNotFoundError):
                await schematics.public_download(build.id, selection.remove_schematics[0])


async def test_an_earlier_version_is_a_published_build_that_does_not_loop_back(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    service, executor, actor, build = await setup(migrated_session_factory)
    assert build.id is not None
    assert actor.account_id is not None
    factory = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)
    earlier, later, unpublished = (
        OtherBuild(submitter_account_id=actor.account_id, submission_status=status, versions=["Java 1.21.0"])
        for status in (BuildStatus.APPROVED, BuildStatus.APPROVED, BuildStatus.PENDING)
    )
    later.predecessor_id, later.iteration_note = build.id, "Smaller"
    async with factory() as uow, uow.builds.editing(actor=actor.account_id, source="test"):
        for item in (earlier, later, unpublished):
            await uow.builds.save(item)
        await uow.commit()

    def link(predecessor_id: int | None) -> EditCommand:
        assert build.id is not None
        values = {"predecessor_id": predecessor_id, "iteration_note": "Faster pistons"}
        return EditCommand(BUILD_EDIT, (LatestRevision(build_target(build.id)),), EditValues.of(values))

    with pytest.raises(BuildEditValidationError):
        await executor(context=ActingContext.direct(actor)).execute(
            EditCommand(
                BUILD_EDIT,
                (LatestRevision(build_target(build.id)),),
                EditValues.of({"predecessor_id": earlier.id}),
            )
        )
    for refused in (later.id, unpublished.id, build.id):
        with pytest.raises(BuildEditValidationError):
            await executor(context=ActingContext.direct(actor)).execute(link(refused))
    await executor(context=ActingContext.direct(actor)).execute(link(earlier.id))

    saved = await service(actor=actor).get(build.id)
    assert saved is not None
    assert (saved.predecessor_id, saved.iteration_note) == (earlier.id, "Faster pistons")


async def test_editors_withdraw_public_schematics_and_only_their_licensors_republish_them(
    migrated_session_factory: async_sessionmaker[AsyncSession], tmp_path: Path
) -> None:
    factory = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)
    _, _, owner, build = await setup(migrated_session_factory)
    owner_id, stranger_id = owner.require_account_id(), owner.require_account_id() + 999
    storage = SchematicStorageService(LocalArtifactStore(tmp_path), uow_factory=factory, actor=owner)
    digest = await storage.put_file(b"schematic bytes", source_format=SchematicFormat.LITEMATIC)
    now = Instant.now()
    async with factory() as uow, uow.builds.editing(actor=owner_id, source="test"):
        schematic_id = await uow.schematic_metadata.record_analysis(
            build.id,
            digest,
            make_analysis(sha256=digest),
            primary=False,
            uploaded_by_account_id=owner_id,
            publication=SchematicPublication(
                SchematicVisibility.PUBLIC_DOWNLOAD, SchematicLicense.CC0_1_0, now, owner_id, now
            ),
        )
        await uow.commit()

    async def change(policy: SchematicRightsPolicy, account_id: int) -> StoredSchematic:
        selection = EditFileSelection(sharing=(SchematicSharingChange(schematic_id, policy),))
        async with factory() as uow, uow.builds.editing(actor=account_id, source="test"):
            files = await uow.submission_drafts.file_edit(uuid4(), build.id, selection, author_account_id=account_id)
            assert files is not None
            stored = await uow.builds.get_for_update(build.id)
            assert stored is not None
            await uow.builds.apply_files(stored, files, account_id)
            found = await uow.schematic_metadata.get_for_build(build.id, schematic_id)
            await uow.commit()
        assert found is not None
        return found

    private = SchematicRightsPolicy(SubmissionSchematicVisibility.REVIEWER_ONLY, None, rights_attested=False)
    by = SchematicRightsPolicy(
        SubmissionSchematicVisibility.PUBLIC_DOWNLOAD, SubmissionSchematicLicense.CC_BY_4_0, rights_attested=True
    )
    withdrawn = await change(private, stranger_id)
    assert (withdrawn.publication.sharing, withdrawn.publication.license) == (
        SchematicSharing.WITHDRAWN,
        SchematicLicense.CC0_1_0,
    )
    with pytest.raises(ValidationError):
        await change(private, owner_id)
    with pytest.raises(AuthorizationError):
        await change(by, stranger_id)
    republished = await change(by, owner_id)
    assert (republished.publication.sharing, republished.publication.license) == (
        SchematicSharing.PUBLIC,
        SchematicLicense.CC_BY_4_0,
    )
