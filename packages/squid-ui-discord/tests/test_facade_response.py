"""Audience-aware static and live facade presentation."""

from typing import Any, cast, override

import discord

import squid_ui as sl
import squid_ui.ext.discord as sd
from squid_ui.ext.discord.target_types import ComponentsV2Target
from squid_ui.ext.discord.testing import InteractionHarness


class FakeClient:
    pass


class Owner:
    pass


class Panel(sl.Component[ComponentsV2Target]):
    @override
    def render(self):
        return sl.heading("Panel")


def installed() -> tuple[sd.Scope[Any], InteractionHarness]:
    client = FakeClient()
    runtime = sd.install(cast(discord.Client, client))
    interaction = InteractionHarness(user_id=7)
    cast(Any, interaction).client = client
    return runtime.scope(Owner()), interaction


async def test_static_response_returns_sent_and_resolves_localization_once() -> None:
    calls = 0

    async def localize(source: sd.contracts.RequestSource) -> sl.text.Localization:
        nonlocal calls
        del source
        calls += 1
        return sl.text.Localization(locale="en-GB")

    client = FakeClient()
    runtime = sd.install(cast(discord.Client, client), sd.Config(localization=localize))
    ui = runtime.scope(Owner())
    interaction = InteractionHarness(user_id=7)
    cast(Any, interaction).client = client

    request = await ui.request(interaction.source)
    outcome = await request.respond("Hello", audience="personal")

    assert isinstance(outcome, sd.Sent)
    assert calls == 1
    assert interaction.response.send_message.await_args.kwargs["content"] == "Hello"
    assert interaction.response.send_message.await_args.kwargs["ephemeral"] is True


async def test_live_response_returns_typed_presentation_and_tracks_owner() -> None:
    ui, interaction = installed()
    panel = Panel()

    request = await ui.request(interaction.source)
    outcome = await request.respond(panel)

    assert isinstance(outcome, sd.Presented)
    assert outcome.component is panel
    await ui.close()
    assert outcome.root.finished


async def test_private_interaction_is_ephemeral() -> None:
    ui, interaction = installed()

    request = await ui.request(interaction.source)
    await request.respond("Secret", audience=sd.Private("sensitive"))

    assert interaction.response.send_message.await_args.kwargs["ephemeral"] is True
