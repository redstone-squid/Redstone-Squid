"""Declarative Screen policy presented only through owner-scoped facades."""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from typing import Any, cast, override

import discord
import pytest

import squid_ui as ui
import squid_ui.ext.discord as sd
from squid_i18n import tr
from squid_ui.ext.discord import Owner, Presented, Rejected, ResponseSpec, Scope, Screen, SessionSpec
from squid_ui.ext.discord.sessions import AdmissionSpec, Reject
from squid_ui.ext.discord.testing import ContextHarness, interaction_harness, message_harness, press_label


class FakeClient:
    """A weak-referenceable installed client double."""


class ScopeOwner:
    pass


def _context(client: FakeClient) -> Any:
    context = ContextHarness(message=message_harness(guild_id=42), bot=client, user_id=7)
    context.guild = context.message.guild
    return cast(Any, context)


@asynccontextmanager
async def _ui() -> AsyncGenerator[tuple[Scope[ScopeOwner], FakeClient]]:
    client = FakeClient()
    runtime = sd.install(cast(discord.Client, client))
    async with runtime.running():
        yield runtime.scope(ScopeOwner()), client


class BasicScreen(Screen[None, ScopeOwner]):
    policy = ResponseSpec(session=SessionSpec("basic"))

    @override
    def render(self):
        return ui.heading("Basic")


async def test_rejected_session_delivers_notice_without_loading_component() -> None:
    async with _ui() as (scope, client):
        context = _context(client)
        loads = 0

        class Exclusive(Screen[None, ScopeOwner]):
            policy = ResponseSpec(
                session=SessionSpec(
                    "exclusive",
                    admission=AdmissionSpec(collision=Reject(notice=tr(t"test-already-open = Already open"))),
                )
            )

            @override
            async def on_load(self) -> None:
                nonlocal loads
                loads += 1

            @override
            def render(self):
                return ui.heading("Exclusive")

        request = await scope.request(context)
        first = await request.respond(Exclusive())
        second = await request.respond(Exclusive())

        assert isinstance(first, Presented)
        assert isinstance(second, Rejected)
        assert loads == 1
        assert context.send.await_count == 2


async def test_facade_attaches_below_parent_session() -> None:
    async with _ui() as (scope, client):
        context = _context(client)
        request = await scope.request(context)
        parent = await request.respond(BasicScreen())
        assert isinstance(parent, Presented)

        child = await request.respond(BasicScreen(), parent=parent.root)

        assert isinstance(child, Presented)
        assert child.session is parent.session
        assert child.session is not None
        assert child.session.parent_of(child.root) is parent.root


async def test_sessionless_screen_uses_personal_invoker_mount() -> None:
    async with _ui() as (scope, client):
        interaction = interaction_harness(user_id=7)
        interaction.client = client
        interaction.guild = message_harness(guild_id=42).guild

        class Plain(Screen[None, ScopeOwner]):
            policy = ResponseSpec(timeout=None)

            @override
            def render(self):
                return ui.heading("Plain")

        request = await scope.request(interaction)
        outcome = await request.respond(Plain())

        assert isinstance(outcome, Presented)
        assert tuple(scope.runtime.sessions.active()) == ()
        assert interaction.response.send_message.await_args.kwargs["ephemeral"] is True
        assert outcome.root.access == Owner(7)


async def test_one_screen_instance_cannot_be_presented_twice() -> None:
    async with _ui() as (scope, client):
        screen = BasicScreen()

        request = await scope.request(_context(client))
        await request.respond(screen)

        request = await scope.request(_context(client))
        with pytest.raises(RuntimeError, match="one presentation attempt"):
            await request.respond(screen)


@pytest.mark.parametrize("answers", [True, False])
async def test_outsider_press_is_answered_with_their_own_message_or_refused(answers: bool) -> None:
    async with _ui() as (scope, client):
        presses: list[sd.OutsiderPress] = []

        class Shared(Screen[None, ScopeOwner]):
            @override
            def render(self):
                return ui.action_row(ui.action("Go", self._go, key="go"))

            async def _go(self, _event: ui.PressEvent[Any]) -> None:
                pytest.fail("an outsider's press must not run the owner's handler")

            @override
            async def answer_outsider(self, request, press):
                presses.append(press)
                return ui.heading("Yours") if answers else None

        opening = interaction_harness(user_id=7)
        opening.client = client
        outcome = await (await scope.request(opening)).respond(Shared())
        assert isinstance(outcome, Presented)

        outsider = interaction_harness(user_id=9)
        outsider.client = client
        await press_label(outcome.root, "Go", outsider)

        assert presses == [sd.OutsiderPress("go")]
        assert outsider.response.send_message.await_args.kwargs["ephemeral"] is True
        assert not outcome.root.finished
