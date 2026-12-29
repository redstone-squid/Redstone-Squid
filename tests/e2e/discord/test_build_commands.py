"""Submit and reopen a private draft through Discord."""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

import simcord

from squid.core.accounts.domain import PrivacyNoticeReceipt
from tests.e2e.discord.environment import command_environment, displayed_text
from tests.e2e.discord.workspace_services import EmptyInference
from tests.support.accounts import FakeAccountRepository, InMemoryAccountService
from tests.support.services import bot_application
from tests.support.submission_form import Drafts, Finalization, Forms, Intake, Schematics

EXTENSION = "squid.bot.submission.cog"


@asynccontextmanager
async def submission() -> AsyncGenerator[tuple[simcord.Env, simcord.MemberActor, Drafts, FakeAccountRepository]]:
    drafts = Drafts()
    accounts = FakeAccountRepository()
    application = bot_application(
        accounts=InMemoryAccountService(accounts),
        schematics=Schematics(),
        submission_forms=Forms(),
        submission_drafts=drafts,
        submission_finalization=Finalization(),
        submission_intake=Intake(),
        submission_inference=EmptyInference(),
    )
    async with command_environment(EXTENSION, "squid.bot.navigation.cog", application=application) as (_, env):
        author = env.guild.add_member(env.create_user("author"))
        accounts.seed_account(author.id, account_id=7, consent=PrivacyNoticeReceipt.grant_current())
        yield env, author, drafts, accounts


async def test_submit_a_named_door_and_find_it_in_private_drafts() -> None:
    async with submission() as (env, author, _, accounts):
        channel = env.guild.create_text_channel("submissions")
        other = env.guild.add_member(env.create_user("other"))
        # The other member has a consented account but owns no drafts.
        accounts.seed_account(other.id, account_id=9, consent=PrivacyNoticeReceipt.grant_current())

        submitted = await author.slash(channel, "submit", name="Aurora")
        assert submitted.response is not None
        assert submitted.response.ephemeral
        chosen = await author.click(submitted.response.message, label="Door")
        assert chosen.followups or chosen.response is not None

        listed = await author.slash(channel, "open", address="/drafts")
        assert listed.response is not None
        assert listed.response.ephemeral
        assert any("Aurora" in line and "In progress" in line for line in displayed_text(listed.response.message))

        reopened = await author.click(listed.response.message, label="Open")
        assert reopened.response is not None
        assert reopened.response.ephemeral
        assert any("Build draft" in line for line in displayed_text(reopened.response.message))

        other_drafts = await other.slash(channel, "open", address="/drafts")
        assert other_drafts.response is not None
        assert other_drafts.response.ephemeral
        assert any("You have no drafts in progress" in line for line in displayed_text(other_drafts.response.message))
