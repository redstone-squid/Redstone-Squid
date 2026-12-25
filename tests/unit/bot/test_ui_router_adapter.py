"""Persistent buttons and direct endpoint calls share the application's delivery path."""

from typing import Any, Literal, Self, cast, override
from unittest.mock import MagicMock

import anyio
import discord
import pytest

import squid.bot.routes
import squid_ui.ext.discord as sd
from squid.bot.routes import AppRequest, ScreenUnavailable, deliver
from squid_ui import LayoutNode, heading
from squid_ui.ext.discord import Presented, Response, ResponseSpec, Screen
from squid_ui.ext.discord.testing import InteractionHarness
from squid_ui.routing import MountedRouter, Router
from tests.support.discord import make_layout_bot


async def test_button_and_direct_call_dispatch_the_same_endpoint() -> None:
    router = Router[AppRequest, ResponseSpec]()
    router.add_middleware(deliver)
    seen: list[tuple[int, int]] = []

    @router.route("/vote/{build_id}")
    async def vote(request: AppRequest, build_id: int) -> Response:
        seen.append((request.user.id, build_id))
        return Response("Recorded.")

    routes = MountedRouter[AppRequest, ResponseSpec]()
    bot = make_layout_bot(routes=routes, add_dynamic_items=MagicMock(), remove_dynamic_items=MagicMock())
    routes.mount("votes", vote)
    bot.add_dynamic_items.assert_called_once()
    dispatch_type = bot.add_dynamic_items.call_args.args[0]
    button = dispatch_type(discord.ui.Button(custom_id=vote.bind(build_id=12).route_id))
    clicked = InteractionHarness(user_id=77, client=bot)
    await button.callback(clicked.source)
    # discord.py cannot find a menu item, so the runtime dispatches it.
    chosen = InteractionHarness(user_id=77, client=bot)
    chosen_source: Any = chosen.source
    chosen_source.data = {"component_type": 26, "custom_id": vote.bind(build_id=12).route_id}
    chosen_source.message = MagicMock(components=[], flags=discord.MessageFlags(components_v2=True))
    await bot.ui.dispatch_unmatched_control(chosen_source)
    direct = InteractionHarness(user_id=77, client=bot)
    await vote(cast(AppRequest, await sd.request(direct.source)), 12)
    assert seen == [(77, 12)] * 3
    clicked.response.send_message.assert_awaited_once()
    chosen.response.send_message.assert_awaited_once()
    direct.response.send_message.assert_awaited_once()
    await bot.ui.close()
    bot.remove_dynamic_items.assert_called_once_with(dispatch_type)


async def test_screen_endpoint_is_delivered_without_a_forwarding_route() -> None:
    router = Router[AppRequest, ResponseSpec]()
    router.add_middleware(deliver)

    class RoutedScreen(Screen):
        @override
        def render(self) -> tuple[()]:
            return ()

        @router.route("/screen")
        @classmethod
        async def open(cls, request: AppRequest) -> Self:
            return cls()

    routes = MountedRouter[AppRequest, ResponseSpec]()
    bot = make_layout_bot(routes=routes, add_dynamic_items=MagicMock(), remove_dynamic_items=MagicMock())
    routes.mount("screens", RoutedScreen.open)
    dispatch_type = bot.add_dynamic_items.call_args.args[0]
    clicked = InteractionHarness(user_id=77, client=bot)
    await dispatch_type(discord.ui.Button(custom_id=RoutedScreen.open.bind().route_id)).callback(clicked.source)
    clicked.response.send_message.assert_awaited_once()
    assert len(router.endpoints()) == 1


async def test_unknown_address_has_a_private_retired_control_reply() -> None:
    routes = MountedRouter[AppRequest, ResponseSpec]()
    bot = make_layout_bot(routes=routes, add_dynamic_items=MagicMock(), remove_dynamic_items=MagicMock())
    dispatch_type = bot.add_dynamic_items.call_args.args[0]
    clicked = InteractionHarness(user_id=77, client=bot)
    await dispatch_type(discord.ui.Button(custom_id="ui:/removed")).callback(clicked.source)
    assert clicked.response.send_message.await_args.kwargs["ephemeral"] is True


@pytest.mark.parametrize("audience", ["public", "personal"])
async def test_watchdog_uses_endpoint_meta_before_delivery(
    audience: Literal["public", "personal"], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(squid.bot.routes, "ACKNOWLEDGEMENT_DELAY_SECONDS", 0)
    clicked = InteractionHarness(user_id=77, client=make_layout_bot())
    router = Router[AppRequest, ResponseSpec]()
    router.add_middleware(deliver)

    @router.route("/slow", meta=ResponseSpec(audience=audience))
    async def slow(request: AppRequest) -> Response:
        while not clicked.response.is_done():
            await anyio.lowlevel.checkpoint()
        return Response("Done.")

    with anyio.fail_after(2):
        await slow(cast(AppRequest, await sd.request(clicked.source)))
    assert clicked.response.defer.await_args.kwargs["ephemeral"] is (audience == "personal")


async def test_domain_errors_are_not_wrapped_by_acknowledgement_task_group() -> None:
    router = Router[AppRequest, ResponseSpec]()
    router.add_middleware(deliver)

    @router.route("/failed")
    async def failed(request: AppRequest) -> None:
        raise ValueError("failed operation")

    clicked = InteractionHarness(user_id=77, client=make_layout_bot())
    with pytest.raises(ValueError, match="failed operation"):
        await failed(cast(AppRequest, await sd.request(clicked.source)))


@pytest.mark.parametrize("slow", [False, True])
async def test_a_takeover_button_replaces_the_live_private_screen(slow: bool, monkeypatch: pytest.MonkeyPatch) -> None:
    router = Router[AppRequest, ResponseSpec]()
    router.add_middleware(deliver)

    class Page(Screen):
        policy = ResponseSpec(audience="personal")

        @override
        def render(self) -> LayoutNode:
            return heading("Page")

        @router.route("/page")
        @classmethod
        async def open(cls, request: AppRequest, missing: bool = False) -> Self:
            while slow and not pressed.response.is_done():
                await anyio.lowlevel.checkpoint()
            if missing:
                raise ScreenUnavailable("Gone")
            return cls()

    routes = MountedRouter[AppRequest, ResponseSpec]()
    bot = make_layout_bot(routes=routes, add_dynamic_items=MagicMock(), remove_dynamic_items=MagicMock())
    routes.mount("pages", Page.open)
    dispatch_type = bot.add_dynamic_items.call_args.args[0]
    # Live screens are found by message ID across the process, so other tests must not share it.
    message_id = 7701 + slow
    opened = InteractionHarness(
        user_id=77, message_id=message_id, client=bot, interaction_type=discord.InteractionType.application_command
    )
    first = await (await sd.request(opened.source)).respond(Page())
    assert isinstance(first, Presented)
    if slow:
        monkeypatch.setattr(squid.bot.routes, "ACKNOWLEDGEMENT_DELAY_SECONDS", 0)

    pressed = InteractionHarness(user_id=77, message_id=message_id, client=bot, ephemeral=True)
    await dispatch_type(discord.ui.Button(custom_id=Page.open.bind(missing=True).in_place().route_id)).callback(
        pressed.source
    )
    assert (len(pressed.edits), len(pressed.sends), first.root.finished) == (0, 1, False)

    pressed = InteractionHarness(user_id=77, message_id=message_id, client=bot, ephemeral=True)
    await dispatch_type(discord.ui.Button(custom_id=Page.open.bind().in_place().route_id)).callback(pressed.source)
    await first.root.wait()
    assert (len(pressed.edits), len(pressed.sends), len(pressed.deletions)) == (1, 0, 0)
    assert (opened.edits, opened.deletions) == ([], [])
    await bot.ui.close()
