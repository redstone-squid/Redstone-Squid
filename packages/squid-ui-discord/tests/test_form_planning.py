"""Form planning rejects impossible presentations before constructing Discord controls."""

from typing import override
from unittest.mock import patch

import discord
import pytest

import squid_ui as ui
from squid_ui.errors import LayoutInvariantError
from squid_ui.ext.discord import Everyone, MessageRoot
from squid_ui.ext.discord.actions import ActionResponder
from squid_ui.ext.discord.form_fields import EntityField
from squid_ui.ext.discord.form_planning import DiscordFormPlan, FieldPlan, TextControl, plan_form
from squid_ui.ext.discord.modal import render_form_modal
from squid_ui.ext.discord.target import DISCORD_V2_DPY27
from squid_ui.ext.discord.target_types import ComponentsV2Target
from squid_ui.ext.discord.testing import commit_render, interaction_harness
from squid_ui.interactions.forms import ChoiceField, FormSpec, TextField
from squid_ui.planning.caches import PartitionHintCache
from squid_ui.planning.planner import plan


async def _submit(_event: ui.SubmitEvent) -> None:
    pass


class _Panel(ui.Component[ComponentsV2Target]):
    def __init__(self, spec: FormSpec) -> None:
        self.spec = spec

    @override
    def render(self) -> ui.LayoutNode:
        return ui.form_trigger("Open", self.spec, key="open", on_submit=_submit)


async def test_declared_form_opens_the_prepared_plan_without_replanning() -> None:
    root = MessageRoot(
        _Panel(FormSpec("Name", (TextField(key="name", label="Name", default="Ada"),))), access=Everyone(), timeout=None
    )
    commit_render(root)
    assert root.plan is not None
    prepared = root.plan.form_plans["open"]
    assert isinstance(prepared, DiscordFormPlan)
    interaction = interaction_harness()
    with patch("squid_ui.ext.discord.actions.build_form_modal", side_effect=AssertionError("replanned declared form")):
        await root.dispatch("open", interaction)
    modal = interaction.response.send_modal.await_args.args[0]
    label = modal.children[0]
    assert isinstance(label, discord.ui.Label)
    assert isinstance(label.component, discord.ui.TextInput)
    assert label.component.default == "Ada"


def test_cached_message_replans_forms_when_defaults_change() -> None:
    cache: PartitionHintCache = PartitionHintCache()
    spec = FormSpec("Name", (TextField(key="name", label="Name", default="Ada"),))
    first = plan(ui.form_trigger("Open", spec, key="open", on_submit=_submit), target=DISCORD_V2_DPY27, cache=cache)
    second = plan(
        ui.form_trigger("Open", spec.with_prefill({"name": "Grace"}), key="open", on_submit=_submit),
        target=DISCORD_V2_DPY27,
        cache=cache,
    )
    prepared_first, prepared_second = first.form_plans["open"], second.form_plans["open"]
    assert isinstance(prepared_first, DiscordFormPlan)
    assert isinstance(prepared_second, DiscordFormPlan)
    field_first, field_second = prepared_first.items[0], prepared_second.items[0]
    assert isinstance(field_first, FieldPlan) and isinstance(field_second, FieldPlan)
    assert isinstance(field_first.control, TextControl) and isinstance(field_second.control, TextControl)
    assert field_first.control.default == "Ada"
    assert field_second.control.default == "Grace"


async def test_dynamic_invalid_form_is_rejected_before_sending_a_modal() -> None:
    spec = FormSpec("Choose", (ChoiceField(key="choice", label="Choice", options=(), required=False),))
    root = MessageRoot(
        _Panel(FormSpec("Name", (TextField(key="name", label="Name"),))), access=Everyone(), timeout=None
    )
    commit_render(root)
    interaction = interaction_harness()
    with pytest.raises(LayoutInvariantError, match="1-25"):
        await ActionResponder(interaction, root).present_form(spec, on_submit=_submit)
    interaction.response.send_modal.assert_not_awaited()


async def test_channel_field_filters_reach_the_native_modal() -> None:
    spec = FormSpec(
        "Channel",
        (
            EntityField(
                key="channel",
                label="Channel",
                entity_type=ui.entity.EntityType.CONVERSATION,
                channel_types=(discord.ChannelType.text,),
                default=ui.entity.EntityRef(ui.entity.EntityKind.CONVERSATION, 123),
            ),
        ),
    )

    async def submitted(_interaction: discord.Interaction, _values: dict[str, object]) -> None:
        pass

    modal = render_form_modal(plan_form(spec), on_submit=submitted)
    label = modal.children[0]
    assert isinstance(label, discord.ui.Label)
    assert isinstance(label.component, discord.ui.ChannelSelect)
    assert label.component.channel_types == [discord.ChannelType.text]
    assert [value.id for value in label.component.default_values] == [123]
