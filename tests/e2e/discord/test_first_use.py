from tests.e2e.discord.environment import command_environment, displayed_text
from tests.e2e.discord.workspace_services import WorkspaceInbox, staff_permissions
from tests.support.accounts import FakeAccountRepository, InMemoryAccountService
from tests.support.services import bot_application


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
        assert not accounts.accounts
        created = await visitor.click(workspace, label="Create account")
        assert created.response is not None
        assert any("1 unread" in text for text in displayed_text(created.response.message))
