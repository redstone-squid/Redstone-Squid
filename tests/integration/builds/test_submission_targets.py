"""PostgreSQL coverage for account-keyed synchronized build targets."""

import math
import uuid
from dataclasses import replace
from functools import partial

import anyio
import pytest
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from whenever import Instant

from squid.bootstrap.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.accounts.domain import PRIVACY_NOTICE_VERSION, IdentityProvider
from squid.core.accounts.models import Account, AccountIdentity
from squid.core.accounts.models import AccountIdentity as AccountIdentityValue
from squid.core.actors import WorkerActor
from squid.core.builds.application import BuildService
from squid.core.builds.application.locks import BuildLockService, BuildLockTracker
from squid.core.builds.application.restrictions import RestrictionService
from squid.core.builds.application.tag_service import BuildTagService
from squid.core.builds.domain import BuildListFilters, BuildStatus
from squid.core.builds.domain.compatibility import CompatibilityChoice, PendingVersionResults
from squid.core.builds.domain.credits import Credit, CreditKind, CreditRole, ProviderIdentity
from squid.core.builds.domain.models import BuildKind
from squid.core.builds.domain.version_spec import EditionSpec, VersionSpec
from squid.core.builds.errors import InvalidBuildError
from squid.core.builds.form import CURRENT_SUBMISSION_SCHEMA_REVISION, SubmissionOrigin
from squid.core.builds.models import Build
from squid.core.cache import TtlCache
from squid.core.creators.models import Creator
from squid.core.errors import DataIntegrityError
from squid.core.events.models import DomainEvent
from squid.core.minecraft_auth.domain.models import MinecraftClientOrigin
from squid.core.minecraft_auth.models import PaperInstallation, PlayerAuthorizationChallenge, PlayerGrant
from squid.core.notifications.domain import NotificationKind, NotificationMessage, SubscriptionKind
from squid.core.notifications.models import InboxNotification, NotificationProfile, NotificationSubscription
from squid.core.pagination import FIRST_PAGE, PageSelector
from squid.core.permissions.domain import BuiltinRoleKeys
from squid.core.permissions.models import (
    PermissionRole,
    PermissionRoleAssignment,
)
from squid.core.schematics.models import BuildSchematic, SchematicFile
from squid.core.submissions.application import ClaimedFinalizationJob, StoredDraft
from squid.core.submissions.application.build_target import SubmissionBuildPreparation
from squid.core.submissions.application.commit import BuildSubmissionExecutor
from squid.core.submissions.domain import (
    BuildSubmissionRejected,
    DraftSnapshot,
    FinalizedBuild,
    NormalizedSubmission,
    SubmissionAttentionIssue,
    SubmissionAttentionReason,
)
from squid.core.submissions.models.entities import SubmissionDraft, SubmissionDraftChange, SubmissionDraftEditor
from squid.core.submissions.models.finalization import SubmissionFinalizationJob
from squid.core.submissions.models.reviews import BuildSubmission
from squid.core.tags.models import TagDefinition
from squid.core.versions.application import VersionService
from squid.core.versions.domain import MinecraftVersion
from tests.support.build_edits import build_edit_session
from tests.support.build_edits import transact_build_edit as transact
from tests.support.database import TEST_WORKER
from tests.support.releases import declared
from tests.support.submission_targets import (
    claim_submission,
    normalized_submission,
    seed_account_and_version,
    submission_build,
)


class NoApprovedTags:
    async def public_definitions(self) -> tuple[TagDefinition, ...]:
        return ()


async def _claim_submission(
    sessions: async_sessionmaker[AsyncSession], payload: NormalizedSubmission
) -> ClaimedFinalizationJob:
    """Persist a fresh draft and payload, then commit its claim before execution."""
    current = Instant.now()
    draft = StoredDraft(
        DraftSnapshot(
            payload.source_draft_id,
            payload.owner_account_id,
            payload.schema_id,
            payload.schema_revision,
            payload.category.value,
        ),
        payload.origin,
        current,
        current,
        current.add(days=7, days_assumed_24h_ok=True),
        source_installation_id=payload.source_installation_id,
    )
    await transact(
        partial(SqlAlchemyUnitOfWork, sessions, TEST_WORKER),
        lambda uow: uow.submission_drafts.create(draft),
        commit=True,
    )
    jobs = partial(SqlAlchemyUnitOfWork, sessions, TEST_WORKER)
    await transact(
        jobs,
        lambda uow: uow.finalization_jobs.enqueue(
            draft, payload, actor_account_id=draft.snapshot.owner_account_id, now=current, expires_at=draft.expires_at
        ),
        commit=True,
    )
    return await claim_submission(jobs, now=current)


async def _execute_submission(
    preparation: SubmissionBuildPreparation, sessions: async_sessionmaker[AsyncSession], payload: NormalizedSubmission
) -> FinalizedBuild | BuildSubmissionRejected:
    claim = await _claim_submission(sessions, payload)
    result = await BuildSubmissionExecutor(
        preparation,
        uow_factory=partial(SqlAlchemyUnitOfWork, sessions, TEST_WORKER),
        actor=WorkerActor(worker_name="submission-finalization"),
    ).execute(claim, now=Instant.now())
    assert result is not None
    return result


async def test_submission_target_persists_only_the_exact_canonical_source_version(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    account_id = await seed_account_and_version(migrated_session_factory)
    repository = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)
    versions = VersionService(
        uow_factory=partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER), actor=TEST_WORKER.effective
    )
    builds = BuildService(
        BuildLockService(
            uow_factory=partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER), tracker=BuildLockTracker()
        ),
        RestrictionService(
            uow_factory=partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER),
            definitions=TtlCache(ttl_seconds=math.inf),
        ),
        BuildTagService(uow_factory=partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)),
        uow_factory=repository,
        actor=TEST_WORKER.effective,
    )
    target = SubmissionBuildPreparation(builds, NoApprovedTags(), versions)
    canonical_draft_id = uuid.UUID("77777777-7777-4777-8777-777777777777")

    result = await _execute_submission(
        target, migrated_session_factory, normalized_submission(account_id, canonical_draft_id, "Java 1.21.0")
    )

    assert isinstance(result, FinalizedBuild)
    build_id = result.build_id
    persisted = await transact(repository, lambda uow: uow.builds.get(build_id))
    assert persisted is not None
    assert persisted.versions == ["Java 1.21.0"]

    unknown_draft_id = uuid.UUID("88888888-8888-4888-8888-888888888888")
    rejected = await _execute_submission(
        target, migrated_session_factory, normalized_submission(account_id, unknown_draft_id, "Java 1.21.99")
    )

    assert rejected == BuildSubmissionRejected(
        (SubmissionAttentionIssue("source_version", SubmissionAttentionReason.UNKNOWN_OPTION),)
    )
    assert (
        await transact(repository, lambda uow: uow.builds.get_by_source_submission_draft_id(unknown_draft_id)) is None
    )

    invalid_build = submission_build(BuildKind.OTHER, account_id)
    invalid_build.version_spec_json = declared("Java 1.21.99")
    with pytest.raises(InvalidBuildError, match="Unknown Java release"):
        await transact(
            repository,
            lambda uow: uow.builds.save(invalid_build),
            commit=True,
        )
    assert invalid_build.id is None
    async with migrated_session_factory() as session:
        assert await session.scalar(select(func.count()).select_from(Build)) == 1

    submission = normalized_submission(account_id, uuid.uuid4(), "Java 1.21.0")
    claimed = VersionSpec(bedrock=EditionSpec())
    result = await _execute_submission(
        target,
        migrated_session_factory,
        replace(submission, spec=replace(submission.spec, version_spec=claimed)),
    )
    assert isinstance(result, FinalizedBuild)
    persisted = await transact(repository, lambda uow: uow.builds.get(result.build_id))
    assert persisted is not None
    assert persisted.version_spec == claimed
    assert persisted.versions == []
    assert persisted.effective_version_names == []


async def test_concurrent_source_draft_writes_publish_and_materialize_one_submission_event(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    account_id = await seed_account_and_version(migrated_session_factory)
    draft_id = uuid.UUID("99999999-9999-4999-8999-999999999999")
    repository = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)
    versions = VersionService(
        uow_factory=partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER), actor=TEST_WORKER.effective
    )
    writer = SubmissionBuildPreparation(
        BuildService(
            BuildLockService(
                uow_factory=partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER),
                tracker=BuildLockTracker(),
            ),
            RestrictionService(
                uow_factory=partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER),
                definitions=TtlCache(ttl_seconds=math.inf),
            ),
            BuildTagService(uow_factory=partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)),
            uow_factory=repository,
            actor=TEST_WORKER.effective,
        ),
        NoApprovedTags(),
        versions,
    )
    claim = await _claim_submission(
        migrated_session_factory, normalized_submission(account_id, draft_id, "Java 1.21.0")
    )
    executor = partial(
        BuildSubmissionExecutor,
        writer,
        uow_factory=partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER),
    )
    results: list[FinalizedBuild | BuildSubmissionRejected | None] = []

    async def create() -> None:
        results.append(
            await executor(actor=WorkerActor(worker_name="submission-finalization")).execute(claim, now=Instant.now())
        )

    async with anyio.create_task_group() as tasks:
        tasks.start_soon(create)
        tasks.start_soon(create)

    assert len(results) == 2
    assert sum(result is None for result in results) == 1
    result = next(result for result in results if result is not None)
    assert isinstance(result, FinalizedBuild)

    async with build_edit_session(migrated_session_factory) as session:
        staff = Account(privacy_notice_version=PRIVACY_NOTICE_VERSION, privacy_notice_acknowledged_at=Instant.now())
        session.add(staff)
        await session.flush()
        role_id = await session.scalar(
            select(PermissionRole.id).where(PermissionRole.builtin_key == BuiltinRoleKeys.GLOBAL_ADMIN)
        )
        assert role_id is not None
        session.add(PermissionRoleAssignment(role_id=role_id, subject_account_id=staff.id))
        session.add(NotificationProfile(account_id=staff.id, web_enabled=True, dm_enabled=False))

    async with migrated_session_factory() as session:
        assert (
            await session.scalar(
                select(func.count()).select_from(Build).where(Build.source_submission_draft_id == draft_id)
            )
            == 1
        )
        events = tuple(
            (
                await session.scalars(
                    select(DomainEvent).where(
                        DomainEvent.event_type == "build.submitted",
                        DomainEvent.aggregate_id == result.build_id,
                    )
                )
            ).all()
        )
    assert len(events) == 1
    event = events[0]
    notification_event = DomainEvent(
        id=event.id,
        event_type=event.event_type,
        aggregate_kind=event.aggregate_kind,
        aggregate_id=event.aggregate_id,
        occurred_at=event.occurred_at,
        payload=event.payload,
        schema_version=event.schema_version,
    )
    notifications = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)

    await transact(notifications, lambda uow: uow.notifications.materialize(notification_event), commit=True)
    await transact(notifications, lambda uow: uow.notifications.materialize(notification_event), commit=True)

    async with migrated_session_factory() as session:
        materialized = tuple(
            (
                await session.scalars(
                    select(InboxNotification).where(InboxNotification.event_id == notification_event.id)
                )
            ).all()
        )
    assert len(materialized) == 1
    assert materialized[0].account_id == staff.id


async def test_account_merge_transfers_submission_and_minecraft_authorization_ownership(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    accounts = partial(
        SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER, verification_code_pepper="test-pepper"
    )
    java_uuid = uuid.UUID("33333333-3333-3333-3333-333333333333")
    survivor = await transact(accounts, lambda uow: uow.accounts.create(), commit=True)
    absorbed = await transact(
        accounts, lambda uow: uow.accounts.create(identities=(AccountIdentityValue.java(java_uuid),)), commit=True
    )
    assert survivor.id is not None
    assert absorbed.id is not None
    draft_id = uuid.UUID("22222222-2222-2222-2222-222222222222")
    installation_id = uuid.UUID("44444444-4444-4444-4444-444444444444")
    challenge_id = uuid.UUID("55555555-5555-5555-5555-555555555555")
    grant_id = uuid.UUID("66666666-6666-6666-6666-666666666666")
    installation_secret_hash = bytes.fromhex("11" * 32)
    seeded_at = Instant.now()
    build = submission_build(BuildKind.UTILITY, absorbed.id)
    build.versions = []
    await transact(
        partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER),
        lambda uow: uow.builds.save(build),
        commit=True,
    )
    assert build.id is not None
    build_id = build.id

    async with build_edit_session(migrated_session_factory) as session:
        session.add_all(
            [
                SubmissionDraft(
                    id=draft_id,
                    owner_account_id=absorbed.id,
                    schema_id="redstone_squid.submission",
                    schema_revision=1,
                    category="utility",
                    origin=SubmissionOrigin.PAPER,
                    source_installation_id=installation_id,
                    expires_at=seeded_at.add(days=7, days_assumed_24h_ok=True),
                ),
                PaperInstallation(
                    id=installation_id,
                    owner_account_id=absorbed.id,
                    label="Merge test",
                    secret_hash=installation_secret_hash,
                ),
                SchematicFile(
                    sha256="merge-test-sha",
                    byte_size=1,
                    source_format="schem",
                    object_key="schematics/me/merge-test-sha",
                ),
            ]
        )
        await session.flush()
        session.add_all(
            [
                # The survivor edits the absorbed account's draft, so the merge makes it the owner.
                SubmissionDraftEditor(draft_id=draft_id, account_id=survivor.id),
                SubmissionDraftChange(
                    draft_id=draft_id,
                    actor_account_id=absorbed.id,
                    base_revision=0,
                    resulting_revision=1,
                    client_instance_id="web-test",
                    idempotency_key="merge-test-key",
                    operations=[{"op": "set"}],
                ),
                BuildSchematic(
                    build_id=build_id,
                    file_sha256="merge-test-sha",
                    is_primary=True,
                    width=1,
                    height=1,
                    length=1,
                    allocated_width=1,
                    allocated_height=1,
                    allocated_length=1,
                    block_count=1,
                    bounding_volume=1,
                    palette_size=1,
                    analyzer_version="test-1",
                    analysis_schema_version=1,
                    visibility="reviewer_only",
                    rights_attested_at=seeded_at,
                    rights_attested_by_account_id=absorbed.id,
                ),
                PlayerAuthorizationChallenge(
                    id=challenge_id,
                    device_code_hash=bytes.fromhex("22" * 32),
                    user_code_hash=bytes.fromhex("33" * 32),
                    origin=MinecraftClientOrigin.PAPER,
                    java_uuid=java_uuid,
                    installation_id=installation_id,
                    installation_credential_version=1,
                    created_at=seeded_at,
                    expires_at=seeded_at.add(minutes=10),
                    approved_by_account_id=absorbed.id,
                    approved_at=seeded_at,
                    exchanged_at=seeded_at,
                ),
            ]
        )
        await session.flush()
        session.add(
            PlayerGrant(
                id=grant_id,
                challenge_id=challenge_id,
                token_hash=bytes.fromhex("44" * 32),
                account_id=absorbed.id,
                java_uuid=java_uuid,
                origin=MinecraftClientOrigin.PAPER,
                installation_id=installation_id,
                installation_credential_version=1,
                issued_at=seeded_at,
                expires_at=seeded_at.add(minutes=5),
            )
        )

    await transact(
        accounts,
        lambda uow: uow.accounts.merge(surviving_account_id=survivor.id, absorbed_account_id=absorbed.id),
        commit=True,
    )

    async with migrated_session_factory() as session:
        build_owner = await session.scalar(select(Build.submitter_account_id).where(Build.id == build_id))
        draft_owner = (
            await session.execute(
                select(SubmissionDraft.owner_account_id, SubmissionDraft.source_installation_id).where(
                    SubmissionDraft.id == draft_id
                )
            )
        ).one()
        editors = (
            await session.scalars(
                select(SubmissionDraftEditor.account_id).where(SubmissionDraftEditor.draft_id == draft_id)
            )
        ).all()
        change_actor = await session.scalar(
            select(SubmissionDraftChange.actor_account_id).where(SubmissionDraftChange.draft_id == draft_id)
        )
        rights_actor = await session.scalar(
            select(BuildSchematic.rights_attested_by_account_id).where(BuildSchematic.build_id == build_id)
        )
        installation = (
            await session.execute(
                select(
                    PaperInstallation.owner_account_id,
                    PaperInstallation.id,
                    PaperInstallation.secret_hash,
                ).where(PaperInstallation.id == installation_id)
            )
        ).one()
        challenge = (
            await session.execute(
                select(
                    PlayerAuthorizationChallenge.approved_by_account_id,
                    PlayerAuthorizationChallenge.java_uuid,
                    PlayerAuthorizationChallenge.installation_id,
                ).where(PlayerAuthorizationChallenge.id == challenge_id)
            )
        ).one()
        grant = (
            await session.execute(
                select(
                    PlayerGrant.account_id,
                    PlayerGrant.java_uuid,
                    PlayerGrant.installation_id,
                ).where(PlayerGrant.id == grant_id)
            )
        ).one()
        java_identity_owner = await session.scalar(
            select(AccountIdentity.account_id).where(
                AccountIdentity.provider == IdentityProvider.JAVA,
                AccountIdentity.subject == str(java_uuid),
            )
        )

    assert build_owner == survivor.id
    assert draft_owner == (survivor.id, installation_id)
    assert editors == []
    assert change_actor == survivor.id
    assert rights_actor == survivor.id
    assert installation == (survivor.id, installation_id, installation_secret_hash)
    assert challenge == (survivor.id, java_uuid, installation_id)
    assert grant == (survivor.id, java_uuid, installation_id)
    assert java_identity_owner == survivor.id
    assert await transact(accounts, lambda uow: uow.accounts.get(absorbed.id)) is None


async def test_account_merge_refuses_to_bless_a_conflicting_finalization_digest(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    accounts = partial(
        SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER, verification_code_pepper="test-pepper"
    )
    survivor = await transact(accounts, lambda uow: uow.accounts.create(), commit=True)
    absorbed = await transact(accounts, lambda uow: uow.accounts.create(), commit=True)
    assert survivor.id is not None
    assert absorbed.id is not None
    draft_id = uuid.UUID("77777777-7777-4777-8777-777777777774")
    queued_at = Instant.now()
    draft = StoredDraft(
        snapshot=DraftSnapshot(
            id=draft_id,
            owner_account_id=absorbed.id,
            schema_id="build_submission.v1",
            schema_revision=CURRENT_SUBMISSION_SCHEMA_REVISION,
            category="other",
        ),
        origin=SubmissionOrigin.WEB,
        created_at=queued_at,
        updated_at=queued_at,
        expires_at=queued_at.add(days=7, days_assumed_24h_ok=True),
    )
    await transact(
        partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER),
        lambda uow: uow.submission_drafts.create(draft),
        commit=True,
    )
    await transact(
        partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER),
        lambda uow: uow.finalization_jobs.enqueue(
            draft,
            normalized_submission(absorbed.id, draft_id, "Java 1.21.0"),
            actor_account_id=draft.snapshot.owner_account_id,
            now=queued_at,
            expires_at=draft.expires_at,
        ),
        commit=True,
    )
    async with build_edit_session(migrated_session_factory) as session:
        await session.execute(
            update(SubmissionFinalizationJob)
            .where(SubmissionFinalizationJob.draft_id == draft_id)
            .values(payload_sha256="0" * 64)
        )

    with pytest.raises(DataIntegrityError, match="integrity check"):
        await transact(
            accounts,
            lambda uow: uow.accounts.merge(surviving_account_id=survivor.id, absorbed_account_id=absorbed.id),
            commit=True,
        )

    assert await transact(accounts, lambda uow: uow.accounts.get(absorbed.id)) is not None
    async with migrated_session_factory() as session:
        draft_owner = await session.scalar(
            select(SubmissionDraft.owner_account_id).where(SubmissionDraft.id == draft_id)
        )
        payload_sha256 = await session.scalar(
            select(SubmissionFinalizationJob.payload_sha256).where(SubmissionFinalizationJob.draft_id == draft_id)
        )
    assert draft_owner == absorbed.id
    assert payload_sha256 == "0" * 64


async def test_review_outcome_notifies_every_maintainer(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    submitter_id = await seed_account_and_version(migrated_session_factory)
    async with build_edit_session(migrated_session_factory) as session:
        creator = Account(privacy_notice_version=PRIVACY_NOTICE_VERSION, privacy_notice_acknowledged_at=Instant.now())
        designer = Account(privacy_notice_version=PRIVACY_NOTICE_VERSION, privacy_notice_acknowledged_at=Instant.now())
        session.add_all([creator, designer])
        await session.flush()
        session.add_all(
            [
                Creator.for_account(creator),
                Creator.for_account(designer),
                AccountIdentity(account_id=creator.id, provider=IdentityProvider.DISCORD, subject="700000000000000011"),
                AccountIdentity(
                    account_id=designer.id, provider=IdentityProvider.DISCORD, subject="700000000000000012"
                ),
                *(
                    NotificationProfile(account_id=account_id, web_enabled=True, dm_enabled=False)
                    for account_id in (submitter_id, creator.id, designer.id)
                ),
            ]
        )
        creator_id = creator.id
    build = submission_build(BuildKind.OTHER, submitter_id)
    build.submission_status = BuildStatus.REJECTED
    build.credits = [
        Credit(who=ProviderIdentity(kind=CreditKind.DISCORD, name="Creator", subject="700000000000000011")),
        Credit(
            who=ProviderIdentity(kind=CreditKind.DISCORD, name="Designer", subject="700000000000000012"),
            role=CreditRole.DESIGNER,
        ),
    ]
    await transact(
        partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER),
        lambda uow: uow.builds.save(build),
        commit=True,
    )
    assert build.id is not None
    async with migrated_session_factory.begin() as session:
        event = DomainEvent(event_type="build.denied", aggregate_kind="build", aggregate_id=build.id)
        session.add(event)
        await session.flush()
        event_id = event.id
    async with migrated_session_factory() as session:
        stored = await session.get_one(DomainEvent, event_id)
        session.expunge(stored)

    notifications = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)
    await transact(notifications, lambda uow: uow.notifications.materialize(stored), commit=True)

    async with migrated_session_factory() as session:
        recipients = set(
            (
                await session.scalars(
                    select(InboxNotification.account_id).where(InboxNotification.event_id == event_id)
                )
            ).all()
        )
    assert recipients == {submitter_id, creator_id}

    # A withdrawn submission is rejected silently.
    async with migrated_session_factory.begin() as session:
        await session.execute(
            update(BuildSubmission).where(BuildSubmission.build_id == build.id).values(decision="cancelled")
        )
        session.add(DomainEvent(event_type="build.denied", aggregate_kind="build", aggregate_id=build.id))
    async with migrated_session_factory() as session:
        withdrawn = await session.scalar(select(DomainEvent).order_by(DomainEvent.id.desc()).limit(1))
        assert withdrawn is not None
        session.expunge(withdrawn)
    await transact(notifications, lambda uow: uow.notifications.materialize(withdrawn), commit=True)
    async with migrated_session_factory() as session:
        assert not (
            await session.scalars(select(InboxNotification).where(InboxNotification.event_id == withdrawn.id))
        ).all()

    # Followers of a credited creator hear when the build is first confirmed.
    async with build_edit_session(migrated_session_factory) as session:
        creator_uuid = await session.scalar(select(Account.public_account_id).where(Account.id == creator_id))
        await session.execute(
            update(BuildSubmission).where(BuildSubmission.build_id == build.id).values(decision="approved")
        )
        await session.execute(update(Build).where(Build.id == build.id).values(submission_status=BuildStatus.APPROVED))
        session.add(
            NotificationSubscription(account_id=designer.id, kind=SubscriptionKind.CREATOR, creator_id=creator_uuid)
        )
        confirmed = await session.scalar(select(DomainEvent).where(DomainEvent.event_type == "build.confirmed"))
        assert confirmed is not None
    await transact(notifications, lambda uow: uow.notifications.materialize(confirmed), commit=True)
    async with migrated_session_factory() as session:
        item = await session.scalar(
            select(InboxNotification).where(InboxNotification.kind == NotificationKind.CREATOR_BUILD_CONFIRMED)
        )
    assert item is not None
    message = NotificationMessage.from_payload(item.kind, item.payload)
    assert message.build is not None
    assert (item.account_id, message.build.id, creator_uuid in message.account_ids) == (designer.id, build.id, True)


async def test_compatibility_tracks_attestations_failures_and_breaking_releases(
    migrated_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    account = await seed_account_and_version(migrated_session_factory)
    repository = partial(SqlAlchemyUnitOfWork, migrated_session_factory, TEST_WORKER)
    starting_version = "Java 1.21.0"
    build = submission_build(BuildKind.DOOR, account)
    build.version_spec_json = declared(starting_version)
    build.compatibility_attestation = CompatibilityChoice(starting_version, "synergy")
    await transact(repository, lambda uow: uow.builds.save(build.copy_for_edit()), commit=True)

    async with repository() as uow:
        (saved,) = (await uow.build_queries.list_page(statuses=frozenset({BuildStatus.PENDING}), page_size=2)).items
        await uow.versions.add(MinecraftVersion("Java", 1, 21, 1))
        await uow.versions.add(MinecraftVersion("Java", 1, 21, 2), breaks_compatibility=True)
        await uow.versions.add(MinecraftVersion("Java", 1, 21, 3))
        await uow.commit()

    async with repository() as uow:
        loaded = await uow.builds.get(saved.id)
        assert loaded is not None
        assert loaded.versions == [starting_version]
        assert loaded.effective_version_names == [starting_version, "Java 1.21.1"]
        attested, assumed = loaded.compatibility_evidence
        assert attested.origin == "attested"
        assert attested.server_key == "synergy"
        assert assumed.origin == "assumed"
        assert assumed.basis_version == starting_version
        page = await uow.build_queries.list_page(
            page_size=10,
            statuses=frozenset({BuildStatus.PENDING}),
            filters=BuildListFilters(version="1.21.1", edition="Java"),
        )
        assert [item.id for item in page.items] == [saved.id]

        await uow.version_reports.report(saved.id, "Java 1.21.1", compatible=False, account_id=account, confirmed=True)
        await uow.version_reports.report(saved.id, "Java 1.21.3", compatible=True, account_id=account, confirmed=True)
        await uow.commit()

    async with repository() as uow:
        await uow.versions.add(MinecraftVersion("Java", 1, 21, 4))
        await uow.commit()

    async with repository() as uow:
        loaded = await uow.builds.get(saved.id)
        assert loaded is not None
        assert loaded.effective_version_names == [starting_version, "Java 1.21.3", "Java 1.21.4"]
        evidence = {item.version: item for item in loaded.compatibility_evidence}
        assert evidence["Java 1.21.1"].origin == "incompatible"
        assert "Java 1.21.2" not in evidence
        assert evidence["Java 1.21.3"].origin == "attested"
        assert evidence["Java 1.21.4"].basis_version == "Java 1.21.3"

    # Members' results wait for confirmation and change nothing until then.
    async with partial(repository, verification_code_pepper="test-pepper")() as uow:
        others = [(await uow.accounts.create()).id for _ in range(2)]
        for member, works in zip(others, (False, True), strict=True):
            await uow.version_reports.report(
                saved.id, "Java 1.21.4", compatible=works, account_id=member, confirmed=False
            )
        await uow.version_reports.report(
            saved.id, "Java 1.21.4", compatible=False, account_id=others[1], confirmed=False
        )
        await uow.commit()
    async with repository() as uow:
        loaded = await uow.builds.get(saved.id)
        assert loaded is not None
        assert "Java 1.21.4" in (loaded.effective_version_names or ())
        assert await uow.version_reports.list_pending(saved.id) == [
            PendingVersionResults(saved.id, "Java 1.21.4", works=0, fails=2)
        ]
        page = await uow.version_reports.page_pending(FIRST_PAGE, 1)
        assert page.items == (PendingVersionResults(saved.id, "Java 1.21.4", works=0, fails=2),)
        assert page.total == 1
        empty = await uow.version_reports.page_pending(PageSelector(offset=1), 1)
        assert empty.total == 1
        assert not empty.items
        reporters = await uow.version_reports.settle_reports(
            saved.id, "Java 1.21.4", compatible=False, reviewer_id=account
        )
        await uow.commit()
    assert set(reporters) == set(others)
    async with repository() as uow:
        loaded = await uow.builds.get(saved.id)
        assert loaded is not None
        assert loaded.effective_version_names == [starting_version, "Java 1.21.3"]
        assert await uow.version_reports.list_pending(saved.id) == []
