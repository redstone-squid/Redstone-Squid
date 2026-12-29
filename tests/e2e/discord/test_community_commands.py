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


def community_moderator(env: simcord.Env, accounts: FakeAccountRepository) -> simcord.MemberActor:
    role = env.guild.create_role(
        "Moderators", permissions=discord.Permissions(manage_guild=True, manage_roles=True, manage_messages=True)
    )
    moderator = env.guild.add_member(env.create_user("moderator"), roles=[role])
    accounts.seed_account(moderator.id, account_id=17, consent=PrivacyNoticeReceipt.grant_current())
    return moderator


async def test_archive_moves_the_linked_message_with_its_attachment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    accounts = FakeAccountRepository()
    application = bot_application(
        accounts=InMemoryAccountService(accounts),
        permissions=staff_permissions(MESSAGE_ARCHIVE_CREATE),
    )
    async with command_environment(ADMIN, application=application) as (bot, env):
        allow_idle_reaction_workers(bot, env, monkeypatch)
        source = env.guild.create_text_channel("source")
        destination = env.guild.create_text_channel("archive")
        moderator = community_moderator(env, accounts)
        builder = env.guild.add_member(env.create_user("builder"))
        message = await builder.send(source, "The original design", attachments=[("notes.txt", b"repeater notes")])

        archived = await moderator.slash(destination, "archive", message=message.jump_url)
        assert archived.response is not None
        assert archived.response.ephemeral
        (copy,) = destination.history()
        assert "The original design" in copy.content
        (attachment,) = copy.attachments
        assert await attachment.read() == b"repeater notes"
        assert message.id not in [item.id for item in source.history()]


async def test_archive_refuses_a_message_the_moderator_cannot_read() -> None:
    accounts = FakeAccountRepository()
    application = bot_application(
        accounts=InMemoryAccountService(accounts), permissions=staff_permissions(MESSAGE_ARCHIVE_CREATE)
    )
    async with command_environment(ADMIN, application=application) as (_, env):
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
        moderator = guild.add_member(user, roles=[moderator_role])
        accounts.seed_account(user.id, account_id=17, consent=PrivacyNoticeReceipt.grant_current())
        builder = guild.add_member(env.create_user("builder"), roles=[reader_role])
        original = await builder.send(source, "The original design")

        denied = await moderator.slash(destination, "archive", message=original.jump_url)
        assert denied.response is not None
        assert any("cannot read that message" in line for line in displayed_text(denied.response.message))
        assert original.id in [item.id for item in source.history()]
