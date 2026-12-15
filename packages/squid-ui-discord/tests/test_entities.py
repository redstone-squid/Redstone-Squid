"""Entity picker semantics, planning, and scene contracts."""

from collections.abc import Awaitable, Callable
from typing import override

import discord
import pytest

import squid_ui as ui
import squid_ui.ext.discord
from squid_ui import scene
from squid_ui.ext.discord import Everyone, MessageRoot
from squid_ui.ext.discord import scene as discord_scene
from squid_ui.ext.discord.limits import Axis
from squid_ui.ext.discord.primitives import EntitySelect
from squid_ui.ext.discord.target_types import ComponentsV2Target
from squid_ui.ext.discord.testing import commit_render, interaction_harness, query, without_capabilities
from squid_ui.interactions import Visibility
from squid_ui.planning.errors import CompositionUnsupportedError
from squid_ui.selectors import select as select_node


async def _ignore(_event: object) -> None: ...


async def _select(_event: ui.EntitySelectionEvent) -> None: ...


class _Responder:
    async def acknowledge(self) -> None: ...

    async def notice(self, text: ui.TextLike, *, visibility: Visibility = Visibility.PRIVATE) -> None: ...

    async def redirect(self, url: str) -> None: ...

    def finish_on_success(self) -> None: ...

    def on_success[ValueT](
        self, callback: Callable[[], Awaitable[ValueT]], *, name: str | None = None
    ) -> ui.runtime.PostCommitOperation[ValueT]:
        raise AssertionError

    async def present_form(
        self, form, *, key: str = "form", on_submit=None, mode=None, label: ui.TextLike = "", record=None
    ) -> None: ...

    def invalidate(self) -> None: ...


def test_entity_reference_rejects_non_positive_ids() -> None:
    with pytest.raises(ValueError, match="positive"):
        ui.entity.EntityRef(ui.entity.EntityKind.USER, 0)


def test_entity_reference_round_trips_integer_and_string_ids_without_ambiguity() -> None:
    integer = ui.entity.EntityRef(ui.entity.EntityKind.USER, 42)
    string = ui.entity.EntityRef(ui.entity.EntityKind.USER, "42")

    assert ui.entity.EntityRef.decode(integer.encode()) == integer
    assert ui.entity.EntityRef.decode(string.encode()) == string


def test_entity_reference_rejects_legacy_presentation_state() -> None:
    with pytest.raises(ValueError, match="tag"):
        ui.entity.EntityRef.decode("user:42")


def test_picker_rejects_incompatible_defaults_and_channel_filters() -> None:
    with pytest.raises(ValueError, match="incompatible"):
        EntitySelect(
            ui.entity.EntityType.USER,
            _select,
            "users",
            default_values=(ui.entity.EntityRef(ui.entity.EntityKind.ROLE, 1),),
        )
    with pytest.raises(ValueError, match="conversation_types"):
        EntitySelect(
            ui.entity.EntityType.ROLE,
            _select,
            "roles",
            conversation_types=(ui.entity.ConversationType.GUILD_TEXT,),
        )


def test_entity_select_costs_an_action_row_and_control() -> None:
    solved = ui.planning.plan(
        EntitySelect(ui.entity.EntityType.USER, _select, "users"), target=squid_ui.ext.discord.DISCORD_V2_DPY27
    )

    assert solved.cost.get(Axis.COMPONENTS) == 2
    # V2 budgets the row and control together on its component axis.
    assert isinstance(solved.scene.body.children[0], discord_scene.EntitySelect)


def test_native_semantic_picker_lowers_to_entity_scene() -> None:
    plan = ui.planning.plan(
        ui.entity_picker(key="users", entity_type=ui.entity.EntityType.USER, on_change=_ignore),
        target=squid_ui.ext.discord.DISCORD_V2_DPY27,
    )

    assert isinstance(plan.scene.expect_body(discord_scene.ComponentsV2).children[0], discord_scene.EntitySelect)


@pytest.mark.parametrize("channel_type", [discord.ChannelType.text, discord.ChannelType.public_thread])
async def test_channel_select_dispatches_resolved_channels_and_threads(channel_type: discord.ChannelType) -> None:
    client = discord.Client(intents=discord.Intents(guilds=True))
    selected: discord.app_commands.AppCommandChannel | discord.app_commands.AppCommandThread
    if channel_type is discord.ChannelType.public_thread:
        selected = discord.app_commands.AppCommandThread(
            state=client._connection,
            guild_id=1,
            data={
                "id": "123456",
                "type": 11,
                "name": "review-thread",
                "permissions": "0",
                "parent_id": "2",
                "owner_id": "3",
                "member_count": 1,
                "message_count": 0,
                "rate_limit_per_user": 0,
                "total_message_sent": 0,
                "thread_metadata": {
                    "archived": False,
                    "auto_archive_duration": 1440,
                    "archive_timestamp": "2026-11-10T22:13:40+00:00",
                },
            },
        )
    else:
        selected = discord.app_commands.AppCommandChannel(
            state=client._connection,
            guild_id=1,
            data={
                "id": "123456",
                "type": 0,
                "name": "review",
                "permissions": "0",
                "position": 0,
                "nsfw": False,
                "flags": 0,
                "rate_limit_per_user": 0,
                "parent_id": None,
                "last_message_id": None,
            },
        )
    seen: list[ui.EntitySelectionEvent] = []

    async def pick(event: ui.EntitySelectionEvent) -> None:
        seen.append(event)

    class Picker(ui.Component[ComponentsV2Target]):
        @override
        def render(self) -> EntitySelect:
            return EntitySelect(ui.entity.EntityType.CONVERSATION, pick, "channel")

    root = MessageRoot(Picker(), access=Everyone(), timeout=None)
    view = commit_render(root)
    select = query(view, select_node(discord.ui.ChannelSelect)).all()[0].node
    # Discord delivers partial application-command objects even for cached guild channels.
    select._values = [selected]

    await select.callback(interaction_harness())

    assert len(seen) == 1
    assert seen[0].values == (ui.entity.EntityRef(ui.entity.EntityKind.CONVERSATION, 123456),)


def test_semantic_picker_uses_enumerated_fallback_without_capability() -> None:
    target = without_capabilities(squid_ui.ext.discord.DISCORD_V2_DPY27, "actions.entity")
    plan = ui.planning.plan(
        ui.entity_picker(
            ui.entity_choice(ui.entity.EntityRef(ui.entity.EntityKind.USER, 1), "Ada"),
            key="users",
            entity_type=ui.entity.EntityType.USER,
            on_change=_ignore,
        ),
        target=target,
    )

    assert isinstance(plan.scene.expect_body(discord_scene.ComponentsV2).children[0], discord_scene.Select)


def test_fallback_entity_picker_drops_an_unenumerated_selection() -> None:
    target = without_capabilities(squid_ui.ext.discord.DISCORD_V2_DPY27, "actions.entity")
    node = ui.entity_picker(
        ui.entity_choice(ui.entity.EntityRef(ui.entity.EntityKind.USER, 1), "Ada"),
        key="users",
        entity_type=ui.entity.EntityType.USER,
        selection=(ui.entity.EntityRef(ui.entity.EntityKind.USER, 999),),
        on_change=_ignore,
    )

    plan = ui.planning.plan(node, target=target)

    picker = plan.scene.expect_body(discord_scene.ComponentsV2).children[0]
    assert isinstance(picker, discord_scene.Select)
    assert all(not option.default for option in picker.options)


def test_semantic_picker_refuses_without_native_capability_or_fallback() -> None:
    target = without_capabilities(squid_ui.ext.discord.DISCORD_V2_DPY27, "actions.entity")

    with pytest.raises(CompositionUnsupportedError):
        ui.planning.plan(
            ui.entity_picker(key="users", entity_type=ui.entity.EntityType.USER, on_change=_ignore), target=target
        )


def test_entity_scene_round_trips_mixed_mentionable_defaults() -> None:
    node = discord_scene.EntitySelect(
        ui.entity.EntityType.MENTIONABLE,
        "mentions",
        default_values=(
            ui.entity.EntityRef(ui.entity.EntityKind.USER, 1),
            ui.entity.EntityRef(ui.entity.EntityKind.ROLE, 2),
        ),
    )
    plan = ui.planning.plan(
        EntitySelect(
            node.entity_type,
            _select,
            node.action,
            default_values=node.default_values,
            max_values=2,
        ),
        target=squid_ui.ext.discord.DISCORD_V2_DPY27,
    )

    assert scene.Codec.loads(scene.Codec.dumps(plan.scene)) == plan.scene


def test_entity_scene_round_trips_string_ids_and_conversation_filters() -> None:
    document = scene.Scene(
        scene.Codec.protocol,
        "discord.components-v2",
        1,
        discord_scene.ComponentsV2(
            (
                discord_scene.EntitySelect(
                    ui.entity.EntityType.CONVERSATION,
                    "conversation",
                    default_values=(ui.entity.EntityRef(ui.entity.EntityKind.CONVERSATION, "C012345"),),
                    conversation_types=(ui.entity.ConversationType.WORKSPACE_PUBLIC,),
                ),
            )
        ),
    )

    assert scene.Codec.loads(scene.Codec.dumps(document)) == document
