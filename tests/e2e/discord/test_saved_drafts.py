"""Browse and reopen saved drafts through the Discord command and routed buttons."""

from unittest.mock import AsyncMock
from uuid import UUID

from whenever import Instant

from squid.core.accounts.domain import PrivacyNoticeReceipt
from squid.core.builds.form import (
    CURRENT_SUBMISSION_SCHEMA,
    CURRENT_SUBMISSION_SCHEMA_REVISION,
    CheckedInFormManifestRegistry,
    SubmissionOrigin,
)
from squid.core.pagination import Page
from squid.core.permissions.application import PermissionService, SubjectRecords
from squid.core.permissions.application.ports import PermissionSubject
from squid.core.permissions.domain import Effect
from squid.core.permissions.models import PermissionGrant
from squid.core.submissions.application import StoredDraft, SubmissionDraftService
from squid.core.submissions.domain import DraftSnapshot, DraftStatus
from tests.e2e.discord.environment import command_environment, displayed_text
from tests.e2e.discord.workspace_services import EmptyInference
from tests.support.accounts import FakeAccountRepository, InMemoryAccountService
from tests.support.acting import FollowsOpener
from tests.support.database import TEST_WORKER
from tests.support.services import bot_application
from tests.support.submission_form import Finalization, Forms, Intake

EXTENSION = "squid.bot.submission.cog"


class Drafts(FollowsOpener, SubmissionDraftService):
    pass


def saved_draft(identifier: int, *, account_id: int = 1, status: DraftStatus = DraftStatus.EDITING) -> StoredDraft:
    now = Instant.now()
    return StoredDraft(
        snapshot=DraftSnapshot(
            UUID(int=identifier),
            account_id,
            CURRENT_SUBMISSION_SCHEMA,
            CURRENT_SUBMISSION_SCHEMA_REVISION,
            "door",
            status=status,
        ),
        origin=SubmissionOrigin.DISCORD,
        created_at=now,
        updated_at=now,
        expires_at=now.add(days=7, days_assumed_24h_ok=True),
    )


async def test_staff_loses_access_to_an_inbox_draft_after_authority_is_revoked() -> None:
    accounts = FakeAccountRepository()
    draft = saved_draft(1, account_id=99, status=DraftStatus.NEEDS_ATTENTION)
    uow = AsyncMock()
    uow.__aenter__.return_value = uow
    uow.submission_drafts.get.return_value = draft
    uow.submission_drafts.list_attention.return_value = Page((draft,), 1, None, None)
    permissions = PermissionService(uow_factory=lambda: uow)
    drafts = Drafts(
        CheckedInFormManifestRegistry(), permissions=permissions, uow_factory=lambda: uow, actor=TEST_WORKER.effective
    )
    application = bot_application(
        accounts=InMemoryAccountService(accounts),
        permissions=permissions,
        submission_drafts=drafts,
        submission_inference=EmptyInference(),
        submission_forms=Forms(),
        submission_intake=Intake(),
        submission_finalization=Finalization(),
    )
    async with command_environment(EXTENSION, "squid.bot.navigation.cog", application=application) as (_, env):
        guild = env.guild
        role = guild.create_role("Draft editors")
        user = env.create_user("reviewer")
        reviewer = guild.add_member(user, roles=[role])
        accounts.seed_account(user.id, account_id=1, consent=PrivacyNoticeReceipt.grant_current())
        grant = PermissionGrant(
            pattern="build.submission.edit",
            effect=int(Effect.ALLOW),
            subject_role_id=role.id,
            subject_guild_id=guild.id,
        )

        async def records(subject: PermissionSubject) -> SubjectRecords:
            allowed = subject.guild_id == guild.id and role.id in subject.discord_role_ids
            return SubjectRecords(subject=subject, epoch=1, grants=(grant,) if allowed else ())

        uow.permissions.load_for_subject.side_effect = records
        channel = guild.create_text_channel("submissions")
        listed = await reviewer.slash(channel, "open", address="/drafts?inbox=true")
        assert listed.response is not None
        assert listed.response.ephemeral
        opened = await reviewer.click(listed.response.message, label="Open")
        assert opened.response is not None
        assert opened.response.ephemeral
        assert any("Build draft" in line for line in displayed_text(opened.response.message))

        guild.remove_member(reviewer)
        reviewer = guild.add_member(user)
        denied = await reviewer.click(listed.response.message, label="Open")

        assert denied.response is not None
        assert denied.response.ephemeral
        text = "\n".join(displayed_text(denied.response.message))
        assert "This action requires build.submission.edit" in text
