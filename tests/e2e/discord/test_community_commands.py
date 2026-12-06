"""Exercise member, moderator and bot-owner commands through Discord."""

import discord
import pytest
import simcord
import wrapture
from discord.ext import commands

from squid.bot.events.spec import extension as events_extension
from squid.bot.recount.spec import extension as recount_extension
from squid.bot.starboard.spec import extension as starboard_extension
from squid.bot.voting.spec import extension as vote_extension
from squid.core.accounts.domain import PrivacyNoticeReceipt
from squid.core.permissions.domain.catalogue import (
    MESSAGE_ARCHIVE_CREATE,
    REDSTONER_PANEL_MANAGE,
    SETTINGS_RUNTIME_VIEW,
    STARBOARD_BOARD_VIEW,
    VOTE_POLL_RECOUNT,
)
from squid.core.starboard.models import StarboardConfig
from squid.core.voting.domain import PollScope, VoteStatus, VoteVisibility
from squid_ui.ext.discord.testing import http_error
from tests.e2e.discord.community_services import (
    Boards,
    CommunitySettings,
    CommunityVotes,
    EmptyDomainEvents,
    ObservedMessages,
    OwnerReports,
    PublishedTags,
    VotePosts,
)
from tests.e2e.discord.environment import allow_idle_reaction_workers, command_environment, displayed_text
from tests.e2e.discord.workspace_services import staff_permissions
from tests.support.accounts import FakeAccountRepository, InMemoryAccountService
from tests.support.services import bot_application
from tests.support.voting import build_snapshot

ADMIN = "squid.bot.admin_cog"


def community_moderator(env: simcord.Env, accounts: FakeAccountRepository) -> simcord.MemberActor:
    role = env.guild.create_role(
        "Moderators", permissions=discord.Permissions(manage_guild=True, manage_roles=True, manage_messages=True)
    )
    moderator = env.guild.add_member(env.create_user("moderator"), roles=[role])
    accounts.seed_account(moderator.id, account_id=17, consent=PrivacyNoticeReceipt.grant_current())
    return moderator


@pytest.mark.parametrize("first_send_fails", [False, True])
async def test_archive_then_paste_moves_the_selected_message_with_its_attachment(
    monkeypatch: pytest.MonkeyPatch,
    first_send_fails: bool,
) -> None:
    accounts = FakeAccountRepository()
    application = bot_application(
        accounts=InMemoryAccountService(accounts),
        permissions=staff_permissions(MESSAGE_ARCHIVE_CREATE),
        error_reports=OwnerReports(),
    )
    async with command_environment(ADMIN, application=application) as (bot, env):
        allow_idle_reaction_workers(bot, env, monkeypatch)
        source = env.guild.create_text_channel("source")
        destination = env.guild.create_text_channel("archive")
        moderator = community_moderator(env, accounts)
        builder = env.guild.add_member(env.create_user("builder"))
        message = await builder.send(source, "The original design", attachments=[("notes.txt", b"repeater notes")])

        selected = await moderator.context_menu(source, "Archive Message", message)
        assert selected.response is not None
        assert selected.response.ephemeral
        assert any("Run /paste" in text for text in displayed_text(selected.response.message))
        assert message.id in [item.id for item in source.history()]

        if first_send_fails:
            edit = wrapture.binding(discord.Interaction, "edit_original_response")
            error = http_error(500, message="archive send failed")
            edit.on_call.raises(error).then(after=1).passes_through()
            with wrapture.timeline(edit):
                failed = await moderator.slash(destination, "paste")
                edit.events.raising(discord.HTTPException).assert_once()
            (captured,) = env.errors
            assert isinstance(captured, discord.app_commands.CommandInvokeError)
            assert captured.original is error
            assert failed.response is not None
            assert any("Something went wrong" in text for text in displayed_text(failed.response.message))
            assert not any("The original design" in item.content for item in destination.history())
            assert message.id in [item.id for item in source.history()]

        pasted = await moderator.slash(destination, "paste")
        assert pasted.response is not None
        copy = pasted.response.message
        assert not copy.flags.ephemeral
        assert "The original design" in copy.content
        assert builder.mention in copy.content
        assert [reaction.emoji for reaction in copy.reactions] == ["❌"]
        (attachment,) = copy.attachments
        assert attachment.filename == "notes.txt"
        assert await attachment.read() == b"repeater notes"
        assert message.id not in [item.id for item in source.history()]

        again = await moderator.slash(destination, "paste")
        assert again.response is not None
        assert any("Select a message" in text for text in displayed_text(again.response.message))


@pytest.mark.parametrize("destination", ["same-channel", "other-user", "other-guild"])
async def test_archive_selection_only_applies_to_its_owner_and_guild(destination: str) -> None:
    accounts = FakeAccountRepository()
    application = bot_application(
        accounts=InMemoryAccountService(accounts), permissions=staff_permissions(MESSAGE_ARCHIVE_CREATE)
    )
    async with command_environment(ADMIN, application=application) as (_, env):
        guild = env.guild
        source = guild.create_text_channel("source")
        moderator = community_moderator(env, accounts)
        builder = guild.add_member(env.create_user("builder"))
        message = await builder.send(source, "The original design")

        await moderator.context_menu(source, "Archive Message", message)
        if destination == "same-channel":
            result = await moderator.slash(source, "paste")
            expected = "Run /paste in a different channel"
        elif destination == "other-user":
            other_role = guild.create_role(
                "Staff", permissions=discord.Permissions(manage_guild=True, manage_messages=True)
            )
            other = guild.add_member(env.create_user("other moderator"), roles=[other_role])
            accounts.seed_account(other.id, account_id=18, consent=PrivacyNoticeReceipt.grant_current())
            result = await other.slash(guild.create_text_channel("archive"), "paste")
            expected = "Select a message"
        else:
            other_guild = env.create_guild("Other guild")
            other_role = other_guild.create_role(
                "Staff", permissions=discord.Permissions(manage_guild=True, manage_messages=True)
            )
            other = other_guild.add_member(moderator.user, roles=[other_role])
            result = await other.slash(other_guild.create_text_channel("archive"), "paste")
            expected = "Select a message"

        assert result.response is not None
        assert any(expected in text for text in displayed_text(result.response.message))
        assert message.id in [item.id for item in source.history()]


async def test_paste_rechecks_source_access_after_a_role_is_removed() -> None:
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
        moderator = guild.add_member(user, roles=[moderator_role, reader_role])
        accounts.seed_account(user.id, account_id=17, consent=PrivacyNoticeReceipt.grant_current())
        builder = guild.add_member(env.create_user("builder"), roles=[reader_role])
        original = await builder.send(source, "The original design")
        selected = await moderator.context_menu(source, "Archive Message", original)
        assert selected.response is not None
        assert any("Run /paste" in line for line in displayed_text(selected.response.message))

        guild.remove_member(user)
        moderator = guild.add_member(user, roles=[moderator_role])
        denied = await moderator.slash(destination, "paste")
        assert denied.response is not None
        assert any(
            "You no longer have access to the source message" in line
            for line in displayed_text(denied.response.message)
        )
        assert original.id in [item.id for item in source.history()]

        retry = await moderator.slash(destination, "paste")
        assert retry.response is not None
        assert any(
            "You no longer have access to the source message" in line for line in displayed_text(retry.response.message)
        )


@pytest.mark.parametrize("entry", ["slash", "prefix"])
async def test_runtime_settings_displays_the_current_value_and_revision(entry: str) -> None:
    accounts = FakeAccountRepository()
    application = bot_application(
        accounts=InMemoryAccountService(accounts),
        permissions=staff_permissions(SETTINGS_RUNTIME_VIEW),
        settings=CommunitySettings(),
    )
    async with command_environment(ADMIN, application=application) as (_, env):
        channel = env.guild.create_text_channel("operators")
        moderator = community_moderator(env, accounts)
        if entry == "slash":
            reply = await moderator.slash(channel, "runtime-settings", setting="welcome_forward_chance")
            assert reply.response is not None
            assert reply.response.ephemeral
            message = reply.response.message
        else:
            await moderator.send(channel, "!runtime-settings welcome_forward_chance")
            message = channel.last_message
            assert message is not None
        text = "\n".join(displayed_text(message))
        assert r"welcome\_forward\_chance: 0.1 (revision 1)" in text
        assert '"type": "number"' in text


@pytest.mark.parametrize(
    ("name", "label", "domain"),
    [("gdb", "Open spreadsheet", "docs.google.com"), ("db", "Open database", "supabase.com")],
)
async def test_owner_shortcuts_deliver_the_destination_link(name: str, label: str, domain: str) -> None:
    async with command_environment(ADMIN) as (bot, env):
        channel = env.guild.create_text_channel("operators")
        owner = env.guild.add_member(env.create_user("owner"))
        bot.owner_id = owner.id
        await owner.send(channel, f"!{name}")
        message = channel.last_message
        assert message is not None
        view = discord.ui.LayoutView.from_message(message)
        (link,) = [item for item in view.walk_children() if isinstance(item, discord.ui.Button) and item.label == label]
        assert link.url is not None
        assert link.url.startswith(f"https://{domain}/")


async def test_owner_sync_copies_commands_to_current_guild() -> None:
    async with command_environment(ADMIN) as (bot, env):
        channel = env.guild.create_text_channel("operators")
        owner = env.guild.add_member(env.create_user("owner"))
        bot.owner_id = owner.id
        await owner.send(channel, "!s *")
        message = channel.last_message
        assert message is not None
        assert any("to the current guild" in text for text in displayed_text(message))
        assert any(
            call.method == "PUT" and call.path.endswith(f"/guilds/{env.guild.id}/commands")
            for call in env.http_requests
        )


async def test_tags_shows_the_published_library_to_a_visitor() -> None:
    application = bot_application(
        accounts=InMemoryAccountService(), permissions=staff_permissions(), tags=PublishedTags()
    )
    async with command_environment(ADMIN, application=application) as (_, env):
        channel = env.guild.create_text_channel("catalogue")
        visitor = env.guild.add_member(env.create_user("visitor"))
        result = await visitor.slash(channel, "tags")
        assert result.response is not None
        assert any("Hip door" in text for text in displayed_text(result.response.message))


async def test_redstoner_deploys_a_public_panel_from_the_home_server() -> None:
    accounts = FakeAccountRepository()
    settings = CommunitySettings()
    application = bot_application(
        accounts=InMemoryAccountService(accounts),
        settings=settings,
        permissions=staff_permissions(REDSTONER_PANEL_MANAGE),
    )
    async with command_environment("squid.bot.give_redstoner_cog", application=application) as (bot, env):
        channel = env.guild.create_text_channel("roles")
        moderator = community_moderator(env, accounts)
        bot.owner_server_id = env.guild.id
        result = await moderator.slash(channel, "redstoner")
        assert result.response is not None
        assert result.response.ephemeral
        await moderator.click(result.response.message, label="Deploy role controls")
        panel = channel.last_message
        assert panel is not None
        assert not panel.flags.ephemeral
        assert "Redstoner role controls" in displayed_text(panel)
        assert any(
            isinstance(item, discord.ui.Button) and item.label == "I'm not a redstoner"
            for item in discord.ui.LayoutView.from_message(panel).walk_children()
        )


async def test_starboard_shows_the_selected_guilds_board() -> None:
    accounts = FakeAccountRepository()
    boards = Boards()
    application = bot_application(
        accounts=InMemoryAccountService(accounts),
        starboards=boards,
        permissions=staff_permissions(STARBOARD_BOARD_VIEW),
    )
    async with command_environment(starboard_extension, application=application) as (_, env):
        channel = env.guild.create_text_channel("staff")
        moderator = community_moderator(env, accounts)
        boards.boards[env.guild.id] = (
            StarboardConfig(id=8, guild_id=env.guild.id, channel_id=channel.id, name="Golden builds"),
        )
        reply = await moderator.slash(channel, "starboard")
        assert reply.response is not None
        assert reply.response.ephemeral
        assert any("Golden builds" in text for text in displayed_text(reply.response.message))


async def test_review_lists_only_the_invoking_guilds_pending_polls() -> None:
    accounts = FakeAccountRepository()
    votes = CommunityVotes()
    application = bot_application(
        accounts=InMemoryAccountService(accounts),
        permissions=staff_permissions(VOTE_POLL_RECOUNT),
        votes=votes,
        domain_events=EmptyDomainEvents(),
    )
    async with command_environment(events_extension, vote_extension, application=application) as (_, env):
        channel = env.guild.create_text_channel("staff")
        moderator = community_moderator(env, accounts)
        votes.reviews[env.guild.id] = (24, 31)
        reply = await moderator.slash(channel, "poll-review")
        assert reply.response is not None
        assert reply.response.ephemeral
        assert "Polls awaiting review: 24, 31" in displayed_text(reply.response.message)


async def test_question_only_publishes_a_poll_with_default_settings() -> None:
    accounts, votes, messages = FakeAccountRepository(), CommunityVotes(), ObservedMessages()
    application = bot_application(
        accounts=InMemoryAccountService(accounts),
        permissions=staff_permissions(),
        votes=votes,
        domain_events=EmptyDomainEvents(),
        messages=messages,
        posts=VotePosts(),
    )
    async with command_environment(events_extension, vote_extension, application=application) as (_, env):
        channel = env.guild.create_text_channel("voting")
        moderator = community_moderator(env, accounts)

        result = await moderator.slash(channel, "poll", question="Ready?")

        assert result.response is not None
        assert result.response.ephemeral
        assert any("Poll published:" in line for line in displayed_text(result.response.message))
        (created,) = votes.poll_creations.records
        values = created.kwargs
        assert values["author_account_id"] == 17
        assert values["guild_id"] == env.guild.id
        assert values["question"] == "Ready?"
        assert values["duration_seconds"] == 86400
        assert values["visibility"] is VoteVisibility.ANONYMOUS_LIVE
        assert values["scope"] is PollScope.GUILD
        assert [(alias.emoji, option.label) for option, alias in values["menu"].rows()] == [("👍", "Yes"), ("👎", "No")]
        (published,) = channel.history()
        votes.poll_attachments.assert_awaited_once_with(42, published.id)


@pytest.mark.parametrize(
    ("options", "notice"),
    [
        ({"question": " "}, "Enter a question between 1 and 300 characters."),
        ({"question": "x" * 301}, "Enter a question between 1 and 300 characters."),
        ({"question": "Ready?", "duration": "31d"}, "Poll duration must be between 1 minute and 30 days."),
        ({"question": "Ready?", "choices": "Red,,Blue"}, "Choices cannot be empty."),
        ({"question": "Ready?", "choices": "x" * 1001}, "Keep the choices within 1000 characters."),
        ({"question": "Ready?", "choices": "👍 | Red, 👍 | Blue"}, "Poll option emojis must be unique."),
        (
            {"question": "Ready?", "scope": "network", "preview": True},
            "You do not have permission to publish to every server.",
        ),
    ],
)
async def test_poll_rejects_bad_arguments_and_unauthorized_network_previews(
    options: dict[str, str | bool], notice: str
) -> None:
    accounts, votes = FakeAccountRepository(), CommunityVotes()
    application = bot_application(
        accounts=InMemoryAccountService(accounts),
        permissions=staff_permissions(),
        votes=votes,
        domain_events=EmptyDomainEvents(),
    )
    async with command_environment(events_extension, vote_extension, application=application) as (_, env):
        channel = env.guild.create_text_channel("voting")
        moderator = community_moderator(env, accounts)

        result = await moderator.slash(channel, "poll", **options)

        assert result.response is not None
        assert result.response.ephemeral
        assert any(notice in line for line in displayed_text(result.response.message))
        votes.poll_creations.assert_not_awaited()
        assert not channel.history()


async def test_poll_preview_shows_question_and_options_without_posting_a_card() -> None:
    accounts = FakeAccountRepository()
    application = bot_application(
        accounts=InMemoryAccountService(accounts),
        permissions=staff_permissions(),
        votes=CommunityVotes(),
        domain_events=EmptyDomainEvents(),
    )
    async with command_environment(events_extension, vote_extension, application=application) as (_, env):
        channel = env.guild.create_text_channel("voting")
        moderator = community_moderator(env, accounts)
        result = await moderator.slash(channel, "poll", question="Which door?", choices="Hip, Vault", preview=True)
        assert result.response is not None
        assert result.response.ephemeral
        text = "\n".join(displayed_text(result.response.message))
        for part in ("Which door?", "Hip", "Vault"):
            assert part in text
        assert channel.history() == []


async def test_message_deletion_vote_posts_a_public_card_for_the_selected_message() -> None:
    accounts = FakeAccountRepository()
    votes = CommunityVotes()
    posts = VotePosts()
    messages = ObservedMessages()
    application = bot_application(
        accounts=InMemoryAccountService(accounts),
        votes=votes,
        domain_events=EmptyDomainEvents(),
        posts=posts,
        messages=messages,
        settings=CommunitySettings(),
    )
    async with command_environment(events_extension, vote_extension, application=application) as (_, env):
        channel = env.guild.create_text_channel("builds")
        voter = community_moderator(env, accounts)
        builder = env.guild.add_member(env.create_user("builder"))
        target = await builder.send(channel, "obsoleted build")
        result = await voter.context_menu(channel, "Vote to Delete", target)
        assert result.response is not None
        assert result.response.ephemeral
        assert "Deletion vote opened." in displayed_text(result.response.message)
        assert votes.deletion_targets == [(17, env.guild.id, channel.id, target.id)]
        card = channel.last_message
        assert card is not None
        assert posts.cards == {"42": (channel.id, card.id)}
        assert [item.id for item in messages.observed] == [card.id]
        assert not card.flags.ephemeral


@pytest.mark.parametrize("entry", ["link", "menu"])
async def test_recount_recognizes_the_selected_closed_vote(entry: str) -> None:
    votes = CommunityVotes()
    application = bot_application(votes=votes, domain_events=EmptyDomainEvents())
    async with command_environment(
        events_extension, vote_extension, starboard_extension, recount_extension, application=application
    ) as (
        _,
        env,
    ):
        channel = env.guild.create_text_channel("voting")
        voter = env.guild.add_member(env.create_user("voter"))
        target = await voter.send(channel, "finished poll")
        votes.cards[target.id] = build_snapshot(status=VoteStatus.CLOSED)
        if entry == "link":
            result = await voter.slash(channel, "recount", message=target.jump_url)
        else:
            result = await voter.context_menu(channel, "Recount reactions", target)
        assert result.response is not None
        assert result.response.ephemeral
        assert "That vote is already closed." in displayed_text(result.response.message)


async def test_owner_error_command_presents_the_reference_saved_with_the_failure() -> None:
    reports = OwnerReports()
    async with command_environment(ADMIN, "squid.bot.log_cog", application=bot_application(error_reports=reports)) as (
        bot,
        env,
    ):
        channel = env.guild.create_text_channel("operators")
        owner = env.guild.add_member(env.create_user("owner"))
        bot.owner_id = owner.id

        await owner.send(channel, "!raise-error")

        ((reference, error),) = reports.failures.items()
        (captured,) = env.errors
        assert isinstance(captured, commands.CommandInvokeError)
        assert captured.original is error
        assert str(error) == "This is a test error."
        reply = channel.last_message
        assert reply is not None
        assert any(reference in text for text in displayed_text(reply))
