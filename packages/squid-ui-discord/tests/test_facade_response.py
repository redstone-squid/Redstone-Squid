"""Audience-aware static and live facade presentation."""

from typing import Any, cast, override

import discord

import squid_ui as ui
import squid_ui.ext.discord as sd
from squid_ui.ext.discord import Config, Presented, Private, Scope, Sent
from squid_ui.ext.discord.target_types import ComponentsV2Target
from squid_ui.ext.discord.testing import InteractionHarness


class FakeClient:
    pass


class Owner:
    pass


class Panel(ui.Component[ComponentsV2Target]):
    @override
    def render(self):
        return ui.heading("Panel")


def installed() -> tuple[Scope[Any], InteractionHarness]:
    client = FakeClient()
    runtime = sd.install(cast(discord.Client, client))
    interaction = InteractionHarness(user_id=7)
    cast(Any, interaction).client = client
    return runtime.scope(Owner()), interaction


async def test_static_response_returns_sent_and_resolves_localization_once() -> None:
    calls = 0

    async def localize(source: sd.contracts.RequestSource) -> ui.text.Localization:
        nonlocal calls
        del source
        calls += 1
        return ui.text.Localization(locale="en-GB")

    client = FakeClient()
    runtime = sd.install(cast(discord.Client, client), Config(localization=localize))
    scope = runtime.scope(Owner())
    interaction = InteractionHarness(user_id=7)
    cast(Any, interaction).client = client

    request = await scope.request(interaction.source)
    outcome = await request.respond("Hello", audience="personal")

    assert isinstance(outcome, Sent)
    assert calls == 1
    assert interaction.response.send_message.await_args.kwargs["content"] == "Hello"
    assert interaction.response.send_message.await_args.kwargs["ephemeral"] is True


async def test_live_response_returns_typed_presentation_and_tracks_owner() -> None:
    scope, interaction = installed()
    panel = Panel()

    request = await scope.request(interaction.source)
    outcome = await request.respond(panel)

    assert isinstance(outcome, Presented)
    assert outcome.component is panel
    await scope.close()
    assert outcome.root.finished


async def test_private_interaction_is_ephemeral() -> None:
    scope, interaction = installed()

    request = await scope.request(interaction.source)
    await request.respond("Secret", audience=Private("sensitive"))

    assert interaction.response.send_message.await_args.kwargs["ephemeral"] is True
