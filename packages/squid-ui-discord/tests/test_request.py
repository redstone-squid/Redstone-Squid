"""One request per Discord event: resolution, memoization, and the response ledger."""

import importlib
import io
from typing import Any, cast, override
from unittest.mock import Mock

import anyio
import discord
import pytest

import squid_ui as sl
import squid_ui.ext.discord as sd
from squid_ui.ext.discord.actions import ActionResponder
from squid_ui.ext.discord.target_types import ComponentsV2Target
from squid_ui.ext.discord.testing import ContextHarness, InteractionHarness
from squid_ui.interactions import ActionEvent, Actor
from squid_ui.interactions.forms import Form, FormResult, IntField, TextField


class FakeClient:
    pass


class Owner:
    pass


class Panel(sl.Component[ComponentsV2Target]):
    @override
    def render(self):
        return sl.heading("Panel")


def installed() -> tuple[sd.Scope[Owner], InteractionHarness]:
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


async def test_reply_to_a_message_checks_host_files_against_the_rendered_assets() -> None:
    ui, _ = installed()
    message = Mock(spec=discord.Message)
    message._state._get_client.return_value = ui.runtime.client
    message.author.id = 7
    request = await ui.request(message)
    host = discord.File(io.BytesIO(b"host"), filename="report.txt")
    try:
        with pytest.raises(sl.errors.LayoutInvariantError, match="share filename"):
            await request.respond(
                sl.download(b"asset", filename="report.txt", key="download"), files=(host,), audience="public"
            )
        message.reply.assert_not_called()
        assert not request.responded
    finally:
        host.close()


async def test_the_same_event_resolves_to_the_same_request() -> None:
    ui, interaction = installed()

    first = await ui.request(interaction.source)
    second = await sd.request(interaction.source)

    assert first is second
    assert first.scope is ui


async def test_an_unowned_request_lands_in_the_app_scope() -> None:
    ui, interaction = installed()

    request = await sd.request(interaction.source)

    assert request.scope is ui.runtime.app
    assert request.owner is ui.runtime.client


async def test_an_owner_claims_a_request_left_waiting_in_the_app_scope() -> None:
    """Middleware resolves before dispatch knows the owner; the owner's claim still wins."""
    ui, interaction = installed()
    early = await sd.request(interaction.source)
    assert early.scope is ui.runtime.app

    claimed = await ui.request(interaction.source)

    assert claimed is early
    assert claimed.scope is ui


async def test_a_request_that_responded_keeps_its_scope() -> None:
    ui, interaction = installed()
    early = await sd.request(interaction.source)
    await early.respond("first")

    with pytest.raises(ValueError, match="already belongs to a different UI scope"):
        await ui.request(interaction.source)
    assert (await sd.request(interaction.source)).scope is ui.runtime.app


@pytest.mark.parametrize("ping_owner", [False, True])
async def test_deferred_response_preserves_allowed_mentions(ping_owner: bool) -> None:
    ui, interaction = installed()
    request = await ui.request(interaction.source)
    mentions = discord.AllowedMentions(users=[discord.Object(42)]) if ping_owner else discord.AllowedMentions.none()

    await request.defer("public")
    await request.respond("Feedback", audience="public", allowed_mentions=mentions)

    assert interaction.edit_original_response.await_args.kwargs["allowed_mentions"] is mentions


@pytest.mark.parametrize("public", [False, True])
async def test_initial_load_completes_the_deferred_response(public: bool) -> None:
    ui, interaction = installed()
    request = await ui.request(interaction.source)

    class LoadingPanel(Panel):
        @override
        async def on_load(self) -> None:
            interaction.response.defer.assert_awaited_once_with(ephemeral=not public, thinking=True)

    await request.respond(LoadingPanel(), audience="public" if public else "personal")
    interaction.edit_original_response.assert_awaited_once()
    interaction.followup.send.assert_not_awaited()
    await request.respond("Next")
    interaction.followup.send.assert_awaited_once()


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


async def test_defer_fixes_the_audience_of_what_follows() -> None:
    ui, interaction = installed()
    request = await ui.request(interaction.source)

    await request.defer("private")
    outcome = await request.respond("Done")

    assert request.deferred == "private"
    assert isinstance(outcome, sd.Sent)
    assert interaction.response.defer.await_args.kwargs == {"ephemeral": True, "thinking": True}
    interaction.edit_original_response.assert_awaited_once()


async def test_only_an_explicit_audience_conflicts_with_a_defer() -> None:
    ui, interaction = installed()
    request = await ui.request(interaction.source)
    await request.defer("private")

    with pytest.raises(RuntimeError, match="audience conflicts"):
        await request.respond("Done", audience="public")


async def test_a_second_response_becomes_a_followup() -> None:
    ui, interaction = installed()
    request = await ui.request(interaction.source)
    await interaction.response.send_message(content="native")
    interaction.followup.send.result = interaction.message

    outcome = await request.respond("facade")

    assert isinstance(outcome, sd.Sent)
    interaction.followup.send.assert_awaited_once()


async def test_a_defer_outside_the_ledger_is_not_claimed() -> None:
    ui, interaction = installed()
    request = await ui.request(interaction.source)
    await interaction.response.defer(ephemeral=True, thinking=True)

    with pytest.raises(RuntimeError, match="deferred outside"):
        await request.respond("facade")
    with pytest.raises(RuntimeError, match="acknowledged outside"):
        await request.defer()


async def test_a_form_is_the_initial_response_and_excludes_content() -> None:
    ui, interaction = installed()
    request = await ui.request(interaction.source)
    modal = discord.ui.Modal(title="Rename")

    await request.form(modal)

    assert interaction.modals[0].args == (modal,)
    with pytest.raises(RuntimeError, match="form response"):
        await request.respond("extra")


async def test_a_form_cannot_follow_a_response() -> None:
    ui, interaction = installed()
    request = await ui.request(interaction.source)
    await request.respond("first")

    with pytest.raises(RuntimeError, match="initial response"):
        await request.form(discord.ui.Modal(title="Late"))


async def test_a_click_resolves_to_its_root_and_scope() -> None:
    ui, interaction = installed()
    root = ui.runtime.mount(Panel(), access=sd.Owner(7))
    ui.runtime._track(ui, root)
    event = ActionEvent(actor=Actor("7"), responder=ActionResponder(cast(Any, interaction.source), root), context=None)

    request = await sd.request(event)
    await request.defer("private")
    outcome = await request.respond("Done")

    assert request.root is root
    assert request.scope is ui
    assert request.interaction is interaction.source
    assert await sd.request(interaction.source) is request
    assert isinstance(outcome, sd.Sent)
    interaction.edit_original_response.assert_awaited_once()


async def test_a_foreign_frontend_event_is_refused() -> None:
    event = ActionEvent(actor=Actor("7"), responder=cast(Any, object()), context=None)

    with pytest.raises(LookupError, match="not Discord"):
        await sd.request(event)


async def test_a_click_claims_a_request_first_seen_as_a_native_interaction() -> None:
    ui, interaction = installed()
    root = ui.runtime.mount(Panel(), access=sd.Owner(7), localization=sl.text.Localization(locale="fr"))
    ui.runtime._track(ui, root)
    early = await sd.request(interaction.source)

    event = ActionEvent(actor=Actor("7"), responder=ActionResponder(interaction.source, root), context=None)
    request = await sd.request(event)

    assert request is early
    assert request.root is root
    assert request.scope is ui
    assert request.localization is root.localization


async def test_request_exposes_the_audience_of_its_first_response() -> None:
    _ui, interaction = installed()
    request = await sd.request(interaction.source)
    assert request.audience is None

    await request.respond("Private", audience="personal")
    assert request.audience == "personal"


async def test_bound_resolution_preserves_deferral_when_claiming_an_early_request() -> None:
    ui, interaction = installed()
    early = await sd.request(interaction.source)
    await early.defer("private")

    claimed = await ui.request(interaction.source)
    outcome = await claimed.respond(Panel())

    assert claimed is early
    assert claimed.scope is ui
    assert isinstance(outcome, sd.Presented)
    interaction.edit_original_response.assert_awaited_once()
    await ui.close()
    assert outcome.root.finished


async def test_another_owner_cannot_claim_a_bound_request() -> None:
    ui, interaction = installed()
    first = await ui.request(interaction.source)
    other = ui.runtime.scope(Owner())

    with pytest.raises(ValueError, match="different UI scope"):
        await other.request(interaction.source)
    assert first.scope is ui


async def test_bound_resolution_rejects_a_different_client() -> None:
    ui, _ = installed()
    _other, interaction = installed()

    with pytest.raises(ValueError, match="different Discord runtime"):
        await ui.request(interaction.source)
    assert "squid_ui.ext.discord.request" not in interaction.extras


async def test_closed_scopes_and_their_memoized_requests_are_rejected() -> None:
    ui, interaction = installed()
    await ui.request(interaction.source)
    await ui.close()

    with pytest.raises(RuntimeError, match="scope is closed"):
        await ui.request(interaction.source)
    with pytest.raises(RuntimeError, match="scope is closed"):
        await sd.request(interaction.source)
    with pytest.raises(RuntimeError, match="no live UI scope"):
        ui.runtime.scope_for(ui.owner)


async def test_an_opened_form_cannot_change_owner() -> None:
    ui, interaction = installed()
    early = await sd.request(interaction.source)
    await early.form(discord.ui.Modal(title="Edit"))

    with pytest.raises(ValueError, match="different UI scope"):
        await ui.request(interaction.source)


async def test_a_finished_component_cannot_fall_back_to_the_application_scope() -> None:
    ui, interaction = installed()
    root = ui.runtime.mount(Panel(), access=sd.Owner(7))
    ui.runtime._track(ui, root)
    event = ActionEvent(actor=Actor("7"), responder=ActionResponder(interaction.source, root), context=None)
    await ui.close()

    with pytest.raises(RuntimeError, match="finished message root"):
        await sd.request(event)


@pytest.mark.parametrize("raw, valid", [("42", True), ("bad", False)])
async def test_typed_form_parses_values_before_dispatch(raw: str, valid: bool, monkeypatch: pytest.MonkeyPatch) -> None:
    class Details(Form):
        title = "Details"
        amount = IntField()
        note = TextField(required=False)

    ui, interaction = installed()
    request = await ui.request(interaction.source)
    form = Details()
    accepted: list[Details] = []
    rejected: list[FormResult] = []
    handlers = []

    def build(spec, *, on_submit, localization):
        handlers.append(on_submit)
        return discord.ui.Modal(title="Details")

    async def submit(current: discord.Interaction, values: Details) -> None:
        accepted.append(values)

    async def invalid(current: discord.Interaction, result: FormResult) -> None:
        rejected.append(result)

    monkeypatch.setattr(importlib.import_module("squid_ui.ext.discord.request"), "build_form_modal", build)
    await request.form(form, on_submit=submit, on_invalid=invalid)
    submission = InteractionHarness()
    await handlers[0](submission.source, {"amount": raw})
    submission.response.defer.assert_awaited_once()
    if valid:
        assert accepted == [form]
        assert form.amount == 42
        assert form.note is None
        assert not rejected
    else:
        assert not accepted
        assert rejected[0].attempted == {"amount": "bad"}
        assert rejected[0].errors
