"""Message context actions and their live Redstoner workspace."""

from types import SimpleNamespace
from typing import cast
from unittest.mock import Mock

import discord

from squid.bot.admin_cog import Admin
from squid.bot.give_redstoner_cog import RedstonerScreen
from squid.bot.utils.permissions import Grants
from squid.core.permissions.domain import PermissionNode
from squid.core.permissions.domain.catalogue import REDSTONER_PANEL_MANAGE
from squid_ui.ext.discord import ScopeKind, SessionSpec
from squid_ui.ext.discord.testing import AsyncCallRecorder
from squid_ui.testing import RecordingResponder, labels, press, press_event


async def test_archive_includes_reactions_and_sticker_links_in_the_copy() -> None:
    message = SimpleNamespace(
        author=SimpleNamespace(id=7, name="builder", mention="<@7>"),
        reactions=(SimpleNamespace(emoji="⭐", count=3), SimpleNamespace(emoji="🔥", count=2)),
        clean_content="A useful old message",
        embeds=(),
        attachments=(),
        stickers=(SimpleNamespace(url="https://cdn.discordapp.com/stickers/123.png"),),
    )
    interaction = Mock(spec=discord.Interaction)
    interaction.edit_original_response = AsyncCallRecorder()
    await Admin._copy_message(cast(discord.Message, message), interaction)

    call = interaction.edit_original_response.await_args
    assert call is not None
    assert "⭐:3 🔥:2" in call.kwargs["content"]
    assert "A useful old message" in call.kwargs["content"]
    assert "https://cdn.discordapp.com/stickers/123.png" in call.kwargs["content"]
    assert "<@7> (builder `<@7>`) wrote:" in call.kwargs["content"]


class AsyncAuthorizer:
    def __init__(self, *, result: bool = True) -> None:
        self.result = result
        self.calls = 0

    async def __call__(self, _node: PermissionNode) -> bool:
        self.calls += 1
        return self.result


class AsyncAction:
    def __init__(self) -> None:
        self.calls = 0

    async def __call__(self) -> None:
        self.calls += 1


def make_redstoner_screen(
    *,
    can_deploy: bool = True,
    allowed: bool = True,
) -> tuple[RedstonerScreen, AsyncAuthorizer, AsyncAction]:
    authorizer = AsyncAuthorizer(result=allowed)
    publisher = AsyncAction()
    return (
        RedstonerScreen(
            guild_id=1,
            role_id=2,
            source_channel_id=3,
            grants=Grants(frozenset({REDSTONER_PANEL_MANAGE} if can_deploy else ()), authorizer),
            publish_panel=publisher,
        ),
        authorizer,
        publisher,
    )


def test_redstoner_screen_is_a_private_user_guild_workspace() -> None:
    screen, _, _ = make_redstoner_screen()

    assert isinstance(screen.__response_spec__.session, SessionSpec)
    assert screen.__response_spec__.session.scope is ScopeKind.USER_GUILD
    assert screen.__response_spec__.audience == "personal"
    assert screen.__response_spec__.timeout == 300
    assert {"Deploy role controls"} <= set(labels(screen.render()))


def test_redstoner_hides_deployment_without_initial_permission() -> None:
    screen, _, _ = make_redstoner_screen(can_deploy=False)

    assert "Deploy role controls" not in labels(screen.render())


async def test_redstoner_rechecks_permission_before_deployment() -> None:
    screen, authorize, publish = make_redstoner_screen(allowed=False)
    responder = RecordingResponder()

    await screen._deploy(press_event(responder=responder))

    assert authorize.calls == 1
    assert publish.calls == 0
    assert len(responder.notices) == 1


async def test_redstoner_deploys_after_permission_recheck() -> None:
    screen, authorize, publish = make_redstoner_screen()
    responder = RecordingResponder()

    await press(screen, "Deploy role controls", responder=responder)

    assert authorize.calls == 1
    assert publish.calls == 1
    assert len(responder.notices) == 1
