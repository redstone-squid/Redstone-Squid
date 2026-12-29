"""Account ownership and catalogue export contracts against the migrated schema."""

import csv
import json
from functools import partial
from io import StringIO
from unittest.mock import Mock
from uuid import uuid4
from zipfile import ZipFile

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from whenever import Instant

from squid.bootstrap.unit_of_work import SqlAlchemyUnitOfWork
from squid.core.accounts.domain import IdentityProvider
from squid.core.accounts.infrastructure.export import AccountExports
from squid.core.accounts.models import Account, AccountIdentity
from squid.core.actors import ActingContext, UserActor
from squid.core.auth.models.sessions import WebSession
from squid.core.builds.application.queries import BuildListSort
from squid.core.builds.domain import BuildListFilters, BuildStatus
from squid.core.builds.form.fields import SubmissionOrigin
from squid.core.builds.models import Build, OtherBuild
from squid.core.catalogue_exports import CatalogueExports
from squid.core.conversations.domain import EntryKind
from squid.core.conversations.models import Conversation, ConversationEntry
from squid.core.events.models import DomainEvent
from squid.core.exports import ExportFormat
from squid.core.media.domain import MediaKind
from squid.core.media.domain.jobs import MediaArtifactRole, MediaJobStatus
from squid.core.media.models import (
    MediaArtifactObjectRecord,
    MediaArtifactRecord,
    MediaDraftReference,
    MediaProcessingJobRecord,
    MediaUploadRecord,
)
from squid.core.messages.models import Message
from squid.core.notifications.domain import NotificationKind, SubscriptionKind
from squid.core.notifications.models import InboxNotification, NotificationSubscription
from squid.core.persistence.unit_of_work import ExportSnapshots, export_snapshot
from squid.core.records.application.read_models import ALL_RECORDS, RecordListSort
from squid.core.reports.domain import ReportKind
from squid.core.reports.models import CatalogueReport
from squid.core.search.domain import SearchRequest, SearchScope
from squid.core.settings.models import DiscordLocalePreference
from squid.core.submissions.models.entities import SubmissionDraft, SubmissionDraftChange, SubmissionDraftEditor
from squid.core.submissions.models.reviews import BuildSubmission
from squid.core.voting.domain.models import (
    BallotChange,
    PollScope,
    VoteChoice,
    VoteKind,
    VoteSessionResult,
    VoteStatus,
    VoteVisibility,
)
from squid.core.voting.models import GenericVoteSession, Vote, VoteBallotEvent, VoteSession, VoteSessionOption
from tests.support.build_edits import build_edit_session
from tests.support.creator_credits import publish_credits


async def test_download_membership_and_file_formats(migrated_session_factory: async_sessionmaker[AsyncSession]) -> None:
    sessions = migrated_session_factory
    async with sessions.begin() as session:
        creator = Account()
        session.add(creator)
        await session.flush()
        creator_id = creator.id
    first, second = await publish_credits(sessions, ["Red", "Squid"], owner=creator_id)
    async with sessions.begin() as session:
        owner = await session.scalar(select(Build.submitter_account_id).where(Build.id == first.build_id))
        assert owner is not None
        session.add(
            NotificationSubscription(
                account_id=owner, kind=SubscriptionKind.CREATOR, creator_id=creator.public_account_id
            )
        )
        submission = await session.scalar(select(BuildSubmission).where(BuildSubmission.build_id == first.build_id))
        assert submission is not None
        submission.content = {"spec": {"description": "Submitted value"}, "private_installation": "sensitive"}
        session.add(AccountIdentity(account_id=owner, provider=IdentityProvider.DISCORD, subject="1001"))
        session.add_all(DiscordLocalePreference(discord_id=id_, locale="zh-CN") for id_ in (1001, 9999))
        session.add_all(
            Message(id=id_, channel_id=1, author_id=id_, content=text)
            for id_, text in ((1001, "Mine"), (9999, "Theirs"))
        )
        now = Instant.now()
        source_id = uuid4()
        draft = SubmissionDraft(
            owner_account_id=creator_id,
            origin=SubmissionOrigin.WEB,
            category="door",
            schema_id="test",
            schema_revision=1,
            source_files=[
                {"id": str(source_id), "filename": "door.png", "size": 20, "url": "https://example.test/private"}
            ],
        )
        poll = VoteSession(
            author_account_id=creator_id,
            kind=VoteKind.GENERIC,
            status=VoteStatus.OPEN,
            result=VoteSessionResult.PENDING,
            pass_threshold=None,
            fail_threshold=None,
        )
        event = DomainEvent(event_type="test", aggregate_kind="account", aggregate_id=owner)
        conversation = Conversation(build_id=first.build_id)
        session.add_all((draft, poll, event, conversation))
        await session.flush()
        draft_id = str(draft.id)
        upload_id = uuid4()
        digest = "a" * 64
        upload = MediaUploadRecord(
            id=upload_id,
            draft_id=draft.id,
            kind=MediaKind.IMAGE,
            source_content_type="image/png",
            source_byte_size=20,
            source_sha256=digest,
            source_object_key="private/raw",
            raw_deleted_at=now,
        )
        artifact_object = MediaArtifactObjectRecord(
            object_key="private/processed",
            sha256=digest,
            byte_size=18,
            first_upload_id=upload_id,
            last_upload_id=upload_id,
        )
        session.add_all((upload, artifact_object))
        await session.flush()
        session.add_all(
            (
                MediaProcessingJobRecord(upload_id=upload_id, status=MediaJobStatus.COMPLETED, completed_at=now),
                MediaDraftReference(draft_id=draft.id, upload_id=upload_id),
                MediaArtifactRecord(
                    upload_id=upload_id,
                    role=MediaArtifactRole.OUTPUT,
                    object_key=artifact_object.object_key,
                    content_type="image/png",
                    byte_size=18,
                    sha256=digest,
                    width=1,
                    height=1,
                ),
            )
        )
        option = VoteSessionOption(
            vote_session_id=poll.id, vote_session=poll, identifier="yes", choice=VoteChoice.GENERIC, position=0
        )
        session.add_all(
            (
                option,
                GenericVoteSession(
                    vote_session_id=poll.id,
                    guild_id=None,
                    question="Keep the door?",
                    visibility=VoteVisibility.ANONYMOUS_HIDDEN,
                    scope=PollScope.NETWORK,
                    deadline=now.add(hours=1),
                ),
            )
        )
        await session.flush()
        session.add_all(
            (
                SubmissionDraftEditor(draft_id=draft.id, account_id=owner),
                SubmissionDraftChange(
                    draft_id=draft.id,
                    actor_account_id=owner,
                    base_revision=0,
                    resulting_revision=1,
                    client_instance_id="private-client-id",
                    idempotency_key="private-retry-key",
                    operations=[{"op": "set", "field": "display_name", "value": "Door"}],
                ),
                Vote(vote_session_id=poll.id, account_id=owner, option_identifier="yes", weight=1),
                VoteBallotEvent(
                    vote_session_id=poll.id,
                    account_id=owner,
                    change=BallotChange.CAST,
                    option_identifier="yes",
                    weight=1,
                    guild_id=None,
                    emoji=None,
                    discord_user_id=None,
                ),
                CatalogueReport(
                    build_id=first.build_id, kind=ReportKind.INCORRECT_DATA, reporter_id=owner, note="Fix size"
                ),
                ConversationEntry(
                    conversation_id=conversation.id, kind=EntryKind.MESSAGE, from_staff=True, body="Add a video"
                ),
                ConversationEntry(
                    conversation_id=conversation.id, kind=EntryKind.NOTE, from_staff=True, body="Staff only"
                ),
                WebSession(
                    account_id=owner, token_hash=b"private-browser-hash", expires_at=now, user_agent="Test browser"
                ),
                InboxNotification(
                    account_id=owner,
                    event_id=event.id,
                    source_key="personal",
                    kind=NotificationKind.DRAFT_SHARED,
                    payload={"draft_id": draft_id},
                    read_at=now,
                ),
                InboxNotification(
                    account_id=owner,
                    event_id=event.id,
                    source_key="staff",
                    kind=NotificationKind.STAFF_BUILD_SUBMITTED,
                    payload={"internal": "staff-only content"},
                ),
            )
        )

    def snapshots(actor: UserActor) -> ExportSnapshots[SqlAlchemyUnitOfWork]:
        return partial(export_snapshot, sessions, SqlAlchemyUnitOfWork, ActingContext.direct(actor))

    def accounts(account_id: int) -> AccountExports:
        actor = UserActor(account_id=account_id)
        return AccountExports(snapshots(actor), actor=actor)

    with (await accounts(owner).download(ExportFormat.JSON)).file as file:
        owner_json = json.load(file)["data"]
    assert owner_json["submissions"][0]["content"] == {"description": "Submitted value"}
    assert owner_json["credits"] == []
    assert owner_json["drafts"] == owner_json["draft_source_files"] == []
    assert owner_json["media_uploads"] == owner_json["draft_media_artifacts"] == []
    assert [row["draft_id"] for row in owner_json["shared_draft_access"]] == [draft_id]
    (change,) = owner_json["draft_changes"]
    assert change["operations"] == [{"op": "set", "field": "display_name", "value": "Door"}]
    assert "idempotency_key" not in change
    assert "client_instance_id" not in change
    assert [row["option_identifier"] for row in owner_json["votes"]] == ["yes"]
    assert [row["change"] for row in owner_json["vote_ballot_events"]] == ["cast"]
    assert owner_json["authored_vote_options"] == []
    assert [row["note"] for row in owner_json["catalogue_reports"]] == ["Fix size"]
    # Staff messages about the owner's submission are theirs; staff notes are not.
    assert [(row["body"], row["submission_id"]) for row in owner_json["conversation_entries"]] == [
        ("Add a video", str(submission.id))
    ]
    (notification,) = owner_json["notifications"]
    assert notification["payload"] == {"draft_id": draft_id}
    assert notification["read_at"]
    assert owner_json["discord_language_preferences"] == [{"discord_id": "1001", "locale": "zh-CN"}]
    assert [row["content"] for row in owner_json["discord_posts"]] == ["Mine"]
    (browser_session,) = owner_json["browser_sessions"]
    assert browser_session["user_agent"] == "Test browser"
    assert "token_hash" not in browser_session

    (subscription,) = owner_json["notification_subscriptions"]
    assert subscription["creator_id"] == str(creator.public_account_id)
    assert subscription["record_id"] is None
    with (await accounts(creator_id).download(ExportFormat.JSON)).file as file:
        creator_json = json.load(file)
    (source,) = creator_json["data"]["draft_source_files"]
    assert source["id"] == str(source_id)
    assert source["filename"] == "door.png"
    assert "url" not in source
    (upload_data,) = creator_json["data"]["media_uploads"]
    assert upload_data["raw_deleted_at"]
    assert "source_object_key" not in upload_data
    (artifact,) = creator_json["data"]["draft_media_artifacts"]
    assert artifact["download_path"] == f"/v1/submissions/drafts/{draft_id}/media/{upload_id}/artifacts/output"
    assert "object_key" not in artifact
    assert [row["question"] for row in creator_json["data"]["authored_vote_sessions"]] == ["Keep the door?"]
    assert [row["identifier"] for row in creator_json["data"]["authored_vote_options"]] == ["yes"]
    for name in ("browser_sessions", "notifications", "catalogue_reports", "votes", "draft_changes"):
        assert creator_json["data"][name] == []
    archive = await accounts(creator_id).download(ExportFormat.CSV)
    with archive.file, ZipFile(archive.file) as bundle:
        manifest = json.loads(bundle.read("manifest.json"))
        assert manifest["tables"] == creator_json["manifest"]["tables"]
        for name in ("credits", "submissions", "submitted_builds"):
            rows = list(csv.DictReader(StringIO(bundle.read(name + ".csv").decode()), quoting=csv.QUOTE_NOTNULL))
            assert rows == creator_json["data"][name]
    assert [credit["name"] for credit in creator_json["data"]["credits"]] == [first.name, second.name]
    assert creator_json["data"]["submissions"] == creator_json["data"]["submitted_builds"] == []

    actor = UserActor(account_id=owner)
    catalogue = CatalogueExports(snapshots(actor), Mock(), Mock(), actor=actor)
    async with build_edit_session(sessions) as session:
        more = [
            OtherBuild(submission_status=BuildStatus.APPROVED, submitter_account_id=owner, ai_generated=False)
            for _ in range(100)
        ]
        session.add_all(more)
        await session.flush()
        expected_ids = [str(build.id) for build in reversed(more)] + [str(first.build_id)]
    build_file = await catalogue.builds(
        ExportFormat.CSV,
        statuses=frozenset({BuildStatus.APPROVED}),
        submitter_account_id=owner,
        filters=BuildListFilters(),
        sort=BuildListSort.ID,
    )
    assert build_file.extension == "csv"
    with build_file.file as file:
        assert [row["id"] for row in csv.DictReader(StringIO(file.read().decode()))] == expected_ids
    records = await catalogue.records(ExportFormat.JSON, filters=ALL_RECORDS, sort=RecordListSort.ID)
    with records.file as file:
        assert "records" in json.load(file)["data"]
    search = await catalogue.search(ExportFormat.JSON, SearchRequest(query="absent", scope=SearchScope.ALL))
    with search.file as file:
        assert json.load(file)["data"]["search"] == []
