from tests.e2e.discord.environment import command_environment, displayed_text
from tests.e2e.discord.workspace_services import WorkspaceInbox, staff_permissions
from tests.support.accounts import FakeAccountRepository, InMemoryAccountService
from tests.support.services import bot_application
from tests.support.submission_form import Drafts, Finalization, Forms, Intake, Schematics


async def test_first_submission_creates_an_account_and_opens_its_draft() -> None:
    accounts = FakeAccountRepository(next_id=37)
    drafts = Drafts()
    application = bot_application(
        accounts=InMemoryAccountService(accounts),
        submission_drafts=drafts,
        submission_forms=Forms(),
        submission_intake=Intake(),
        schematics=Schematics(),
        submission_finalization=Finalization(),
    )
    async with command_environment("squid.bot.submission.cog", application=application) as (_, env):
        channel = env.guild.create_text_channel("submissions")
        alice = env.guild.add_member(env.create_user("Alice"))

        opened = await alice.slash(channel, "build submit", name="Alice's door")
        assert opened.response is not None
        assert opened.response.ephemeral
        assert not opened.followups
        assert accounts.accounts[37].consent is None
        assert drafts.current is not None
        assert drafts.current.snapshot.owner_account_id == 37
        assert drafts.current.snapshot.answers["display_name"] == "Alice's door"
        assert any("Alice's door" in text for text in displayed_text(opened.response.message))


async def test_notifications_invite_new_users_to_create_an_account() -> None:
    accounts = FakeAccountRepository(next_id=37)
    application = bot_application(
        accounts=InMemoryAccountService(accounts), notifications=WorkspaceInbox(37), permissions=staff_permissions()
    )
    async with command_environment("squid.bot.notifications_cog", application=application) as (_, env):
        channel = env.guild.create_text_channel("community")
        visitor = env.guild.add_member(env.create_user("visitor"))

        result = await visitor.slash(channel, "notifications")

        assert result.response is not None
        assert result.response.ephemeral
        workspace = result.response.message
        assert any("Create an account to access your inbox" in text for text in displayed_text(workspace))
        assert not result.followups
        assert not accounts.accounts
        created = await visitor.click(workspace, label="Create account")
        assert created.response is not None
        assert any("1 unread" in text for text in displayed_text(created.response.message))
