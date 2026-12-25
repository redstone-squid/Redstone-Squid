"""One request per Discord event: resolution, memoization, and the response ledger."""

from typing import Any, cast

import anyio
import discord
import pytest

import squid_ui.ext.discord as sd
from squid_ui import paragraph
from squid_ui.ext.discord import Scope, Sent
from squid_ui.ext.discord.testing import ContextHarness, InteractionHarness, StagedForm
from squid_ui.interactions.forms import Form, FormResult, IntField, TextField


class FakeClient:
    pass


class Owner:
    pass


def installed() -> tuple[Scope[Owner], InteractionHarness]:
    client = FakeClient()
    runtime = sd.install(cast(discord.Client, client))
    interaction = InteractionHarness(user_id=7, client=client)
    return runtime.scope(Owner()), interaction


async def test_request_normalizes_an_interaction() -> None:
    ui, interaction = installed()

    request = await ui.request(interaction.source)

    assert request.kind == "interaction"
    assert request.interaction is interaction.source
    assert request.context is None
    assert request.user.id == 7
    assert request.guild is interaction.guild
    assert request.owner is ui.owner
    assert request.runtime is ui.runtime
    assert request.localization is ui.runtime.defaults.localization


async def test_request_normalizes_a_command_context() -> None:
    ui, _ = installed()
    context = ContextHarness(bot=ui.runtime.client, user_id=3)

    request = await ui.request(context.source)

    assert request.kind == "context"
    assert request.context is context.source
    assert request.interaction is None
    assert request.user.id == 3


@pytest.mark.parametrize("ping_owner", [False, True])
async def test_deferred_response_preserves_allowed_mentions(ping_owner: bool) -> None:
    ui, interaction = installed()
    request = await ui.request(interaction.source)
    mentions = discord.AllowedMentions(users=[discord.Object(42)]) if ping_owner else discord.AllowedMentions.none()

    await request.defer("public")
    await request.respond("Feedback", audience="public", allowed_mentions=mentions)

    assert interaction.edit_original_response.await_args.kwargs["allowed_mentions"] is mentions


async def test_concurrent_deferrals_share_the_response_slot() -> None:
    ui, interaction = installed()
    request = await ui.request(interaction.source)
    original = interaction.response.defer.callback
    assert original is not None

    async def delayed(**kwargs: Any) -> None:
        await anyio.lowlevel.checkpoint()
        await original(**kwargs)

    interaction.response.defer.callback = delayed
    async with anyio.create_task_group() as tasks:
        tasks.start_soon(request.defer, "private")
        tasks.start_soon(request.defer, "public")
    interaction.response.defer.assert_awaited_once()
    assert request.deferred == "private"


async def test_a_second_response_becomes_a_followup() -> None:
    ui, interaction = installed()
    request = await ui.request(interaction.source)
    await interaction.response.send_message(content="native")
    interaction.followup.send.result = interaction.message

    outcome = await request.respond("facade")

    assert isinstance(outcome, Sent)
    interaction.followup.send.assert_awaited_once()


async def test_a_form_cannot_follow_a_response() -> None:
    ui, interaction = installed()
    request = await ui.request(interaction.source)
    await request.respond("first")

    with pytest.raises(RuntimeError, match="initial response"):
        await request.form(discord.ui.Modal(title="Late"))


async def test_another_owner_cannot_claim_a_bound_request() -> None:
    ui, interaction = installed()
    first = await ui.request(interaction.source)
    other = ui.runtime.scope(Owner())

    with pytest.raises(ValueError, match="different UI scope"):
        await other.request(interaction.source)
    assert first.scope is ui


@pytest.mark.parametrize("raw, valid", [("42", True), ("bad", False)])
async def test_typed_form_parses_values_before_dispatch(raw: str, valid: bool) -> None:
    class Details(Form):
        title = "Details"
        amount = IntField()
        note = TextField(required=False)

    ui, interaction = installed()
    request = await ui.request(interaction.source)
    form = Details()
    accepted: list[Details] = []
    rejected: list[FormResult] = []

    async def submit(current: discord.Interaction, values: Details) -> None:
        accepted.append(values)

    async def invalid(current: discord.Interaction, result: FormResult) -> None:
        rejected.append(result)

    await request.form(form, on_submit=submit, on_invalid=invalid)
    modal = StagedForm(interaction.modals[0].args[0], client=ui.runtime.client, user_id=interaction.user.id)
    submission = await modal.submit({"amount": raw})
    submission.response.defer.assert_awaited_once()
    if valid:
        [answers] = accepted
        assert answers.amount == 42
        assert answers.note is None
        assert not rejected
    else:
        assert not accepted
        assert rejected[0].attempted["amount"] == "bad"
        assert rejected[0].errors


@pytest.mark.parametrize("private", [True, False])
async def test_a_prompt_outcome_only_takes_over_a_private_message(private: bool) -> None:
    ui, _ = installed()

    def press() -> InteractionHarness:
        return InteractionHarness(user_id=7, client=ui.runtime.client, ephemeral=private)

    replaced = press()
    await (await ui.request(replaced.source)).replace(paragraph("Withdrawn"))
    assert (len(replaced.edits), len(replaced.sends)) == ((1, 0) if private else (0, 1))

    dismissed = press()
    assert await (await ui.request(dismissed.source)).dismiss() is private
    assert (len(dismissed.deletions), len(dismissed.sends)) == (int(private), 0)
