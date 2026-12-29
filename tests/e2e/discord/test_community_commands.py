"""Archive messages through Discord."""

import discord
import pytest
import simcord

from squid.core.accounts.domain import PrivacyNoticeReceipt
from squid.core.permissions.domain.catalogue import (
    MESSAGE_ARCHIVE_CREATE,
)
from tests.e2e.discord.environment import allow_idle_reaction_workers, command_environment, displayed_text
from tests.e2e.discord.workspace_services import staff_permissions
from tests.support.accounts import FakeAccountRepository, InMemoryAccountService
from tests.support.services import bot_application

ADMIN = "squid.bot.admin_cog"
MESSAGE_ACTIONS = "squid.bot.message_actions"


def community_moderator(env: simcord.Env, accounts: FakeAccountRepository) -> simcord.MemberActor:
    role = env.guild.create_role(
        "Moderators", permissions=discord.Permissions(manage_guild=True, manage_roles=True, manage_messages=True)
    )
    moderator = env.guild.add_member(env.create_user("moderator"), roles=[role])
    accounts.seed_account(moderator.id, account_id=17, consent=PrivacyNoticeReceipt.grant_current())
    return moderator


async def test_archive_then_paste_moves_the_selected_message_with_its_attachment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    accounts = FakeAccountRepository()
    application = bot_application(
        accounts=InMemoryAccountService(accounts),
        permissions=staff_permissions(MESSAGE_ARCHIVE_CREATE),
    )
    async with command_environment(ADMIN, MESSAGE_ACTIONS, application=application) as (bot, env):
        allow_idle_reaction_workers(bot, env, monkeypatch)
        source = env.guild.create_text_channel("source")
        destination = env.guild.create_text_channel("archive")
        moderator = community_moderator(env, accounts)
        builder = env.guild.add_member(env.create_user("builder"))
        message = await builder.send(source, "The original design", attachments=[("notes.txt", b"repeater notes")])

        actions = await moderator.context_menu(source, "Squid actions", message)
        assert actions.response is not None
        selected = await moderator.click(actions.response.message, label="Archive Message")
        assert selected.response is not None
        assert selected.response.ephemeral
        assert any("Run </paste:" in text for text in displayed_text(selected.response.message))
        assert message.id in [item.id for item in source.history()]

        pasted = await moderator.slash(destination, "paste")
        assert pasted.response is not None
        copy = pasted.response.message
        assert not copy.flags.ephemeral
        assert "The original design" in copy.content
        (attachment,) = copy.attachments
        assert await attachment.read() == b"repeater notes"
        assert message.id not in [item.id for item in source.history()]


async def test_paste_rechecks_source_access_after_a_role_is_removed() -> None:
    accounts = FakeAccountRepository()
    application = bot_application(
        accounts=InMemoryAccountService(accounts), permissions=staff_permissions(MESSAGE_ARCHIVE_CREATE)
    )
    async with command_environment(ADMIN, MESSAGE_ACTIONS, application=application) as (_, env):
        guild = env.guild
        moderator_role = guild.create_role(
            "Moderators", permissions=discord.Permissions(manage_guild=True, manage_messages=True)
        )
        reader_role = guild.create_role("Source readers")
        source = guild.create_text_channel(
            "source",
            overwrites={
                guild.default_role: discord.PermissionOverwrite(view_channel=False),
                reader_role: discord.PermissionOverwrite(view_channel=True, read_message_history=True),
            },
        )
        destination = guild.create_text_channel("archive")
        user = env.create_user("moderator")
        moderator = guild.add_member(user, roles=[moderator_role, reader_role])
        accounts.seed_account(user.id, account_id=17, consent=PrivacyNoticeReceipt.grant_current())
        builder = guild.add_member(env.create_user("builder"), roles=[reader_role])
        original = await builder.send(source, "The original design")
        actions = await moderator.context_menu(source, "Squid actions", original)
        assert actions.response is not None
        selected = await moderator.click(actions.response.message, label="Archive Message")
        assert selected.response is not None
        assert any("Run </paste:" in line for line in displayed_text(selected.response.message))

        guild.remove_member(user)
        moderator = guild.add_member(user, roles=[moderator_role])
        denied = await moderator.slash(destination, "paste")
        assert denied.response is not None
        assert any(
            "You no longer have access to the source message" in line
            for line in displayed_text(denied.response.message)
        )
        assert original.id in [item.id for item in source.history()]
