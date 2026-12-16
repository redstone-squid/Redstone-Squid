"""Tests for the server settings panel."""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, cast, override

import discord
import pytest

import squid.bot.settings.screen as settings_view
import squid_ui as ui
from squid.bot.settings.personal import PersonalSettings
from squid.bot.settings.screen import SettingsPanel
from squid.bot.utils.permissions import Grants
from squid.core.actors import Actor, UserActor
from squid.core.edits.application import EditRunner
from squid.core.edits.domain import (
    EditCommand,
    EditOutcome,
    EditReceipt,
    EditResult,
    EditValues,
    Revision,
    RevisionConflictError,
)
from squid.core.errors import AuthorizationError
from squid.core.permissions.domain import PermissionNode
from squid.core.permissions.domain.catalogue import SETTINGS_SERVER_EDIT, SETTINGS_SERVER_VIEW, SETTINGS_VOTING_EDIT
from squid.core.settings.application import SettingsService
from squid.core.settings.domain import ScalarChannelSetting, Setting, SettingOptions
from squid.core.settings.domain.guild import CHANNEL_FIELDS, GuildSettings
from squid.core.voting.application import VoteService
from squid.core.voting.domain import EmojiPreset, RoleWeight, VoteKind, VoteMenu, VoteOption
from squid.core.voting.domain.models import VoteConfiguration
from squid_reactivity import transaction
from squid_ui.ext.discord import DiscordUIRuntime, MessageRoot, Owner
from squid_ui.ext.discord.testing import commit_render, delivered_to, interaction_harness, message_harness
from tests.support.acting import ActorBound
from tests.support.discord import FakeClient, make_layout_bot
from tests.support.edits import bound_revisions
from tests.support.grants import grants
from tests.support.services import bot_application

GUILD_ID = 7
EVERYTHING = (SETTINGS_SERVER_VIEW, SETTINGS_SERVER_EDIT, SETTINGS_VOTING_EDIT)


@dataclass(slots=True)
class FakeChannel:
    id: int
    name: str
    type: discord.ChannelType = discord.ChannelType.text


@dataclass(slots=True)
class FakeRole:
    id: int
    name: str


class FakeGuild:
    me: None = None

    def __init__(self, channels: dict[int, str], roles: dict[int, str]) -> None:
        self.id = GUILD_ID
        self.channels = [FakeChannel(channel_id, name) for channel_id, name in channels.items()]
        self._channels = channels
        self._roles = roles

    def get_channel_or_thread(self, channel_id: int) -> FakeChannel | None:
        name = self._channels.get(channel_id)
        return None if name is None else FakeChannel(channel_id, name)

    def get_role(self, role_id: int) -> FakeRole | None:
        name = self._roles.get(role_id)
        return None if name is None else FakeRole(role_id, name)


class FakeSettingsService(SettingsService):
    def __init__(self, stored: dict[str, int | None] | None = None) -> None:
        self.stored = dict(stored or {})
        self.locale: str | None = None
        self.revision = 1
        self.votes = FakeVoteService()
        self.channel_writes: list[tuple[int, ScalarChannelSetting, int]] = []
        self.clears: list[tuple[int, Setting]] = []

    @override
    async def guild_snapshot(self, guild_id: int) -> tuple[GuildSettings, int]:
        voting = {}
        for kind in VoteKind:
            weights = await self.votes.list_role_weights(guild_id, kind)
            voting[kind] = VoteConfiguration(None, tuple(weight for weight in weights if weight.kind == kind))
        return GuildSettings(
            **{name: self.stored.get(key) for key, name in CHANNEL_FIELDS.items()}, locale=self.locale, voting=voting
        ), self.revision

    @override
    async def get_all(self, server_id: int) -> SettingOptions:
        del server_id
        return cast(SettingOptions, dict(self.stored))

    @override
    async def get_locale(self, server_id: int) -> str | None:
        del server_id
        return self.locale


class FakeVoteService(VoteService):
    def __init__(self) -> None:
        self.role_weights: tuple[RoleWeight, ...] = ()
        self.role_weight_error: RuntimeError | None = None

    @override
    async def configuration(self, guild_id: int, kind: VoteKind) -> VoteConfiguration:
        return VoteConfiguration(None, self.role_weights)

    @override
    async def emoji_preset(self, guild_id: int, kind: VoteKind) -> EmojiPreset:
        return EmojiPreset(guild_id, kind, VoteMenu(()))

    @override
    async def list_role_weights(self, guild_id: int, kind: VoteKind) -> tuple[RoleWeight, ...]:
        del guild_id, kind
        if self.role_weight_error is not None:
            raise self.role_weight_error
        return self.role_weights

    async def set_emoji_preset(self, guild_id: int, kind: VoteKind, options: Sequence[VoteOption]) -> None:
        del guild_id, kind, options

    async def set_role_weight(self, weight: RoleWeight) -> None:
        self.role_weights = (*self.role_weights, weight)

    async def remove_role_weight(self, guild_id: int, kind: VoteKind, role_id: int) -> None:
        self.role_weights = tuple(
            weight
            for weight in self.role_weights
            if (weight.guild_id, weight.kind, weight.role_id) != (guild_id, kind, role_id)
        )

    async def reset_configuration(self, guild_id: int, kind: VoteKind | None = None) -> None:
        del guild_id, kind
        self.role_weights = ()


def make_guild(*, channels: dict[int, str] | None = None, roles: dict[int, str] | None = None) -> Any:
    """A guild stub exposing only the lookups the panel performs."""
    channels = channels or {}
    roles = roles or {}
    return FakeGuild(channels, roles)


def make_component_panel(
    *,
    stored: dict[str, int | None] | None = None,
    channels: dict[int, str] | None = None,
) -> tuple[SettingsPanel, FakeSettingsService, MessageRoot]:
    """The mounted panel and the settings service behind it."""
    settings = FakeSettingsService(stored)
    votes = settings.votes

    async def actor() -> Actor:
        return UserActor(account_id=1, guild_id=GUILD_ID)

    class Edits(ActorBound, EditRunner):
        @override
        async def execute(self, command: EditCommand) -> EditResult:
            return await execute(command, self.acting_actor())

    async def execute(command: EditCommand, actor: Actor) -> EditResult:
        if not await panel.settings.grants.allows(SETTINGS_SERVER_EDIT):
            raise AuthorizationError
        if bound_revisions(command)[0].value != settings.revision:
            raise RevisionConflictError(bound_revisions(command)[0], settings.revision)
        current, _ = await settings.guild_snapshot(GUILD_ID)
        before = EditValues.of(current.model_dump(mode="json"))
        after = before.patch(command.values)
        values = after.unpack()
        for key, name in CHANNEL_FIELDS.items():
            if values[name] == getattr(current, name):
                continue
            channel = cast(int | None, values[name])
            if channel is None:
                settings.clears.append((GUILD_ID, key))
                settings.stored.pop(key, None)
            else:
                settings.channel_writes.append((GUILD_ID, key, channel))
                settings.stored[key] = channel
        settings.locale = cast(str | None, values["locale"])
        voting = GuildSettings.model_validate(values).voting
        votes.role_weights = tuple(weight for configuration in voting.values() for weight in configuration.weights)
        settings.revision += int(before != after)
        versions = (Revision(bound_revisions(command)[0].target, settings.revision),)
        receipt = EditReceipt(command, before, after, versions)
        return EditResult(
            EditOutcome(
                command.operation_id, actor.key, command.fingerprint, versions, changed=before != after, final=False
            ),
            receipt,
        )

    panel = SettingsPanel(
        personal_settings_id=PersonalSettings.open.custom_id(),
        client=FakeClient.serving(bot_application(settings=settings, edits=Edits())),
        actor=actor,
        guild=make_guild(channels=channels if channels is not None else {12: "general"}),
        grants=grants(*EVERYTHING),
    )
    bot = make_layout_bot()
    message_root = DiscordUIRuntime.of(bot).defaults.mount(panel, access=Owner(1), timeout=300)
    return panel, settings, message_root


async def test_a_channel_saved_before_a_later_failure_is_not_left_applied() -> None:
    """Rollback must restore mutations inside the panel's channel dictionary.

    Restoring only attribute assignments would miss these changes; this checks UI state,
    not rollback of the settings service write.
    """
    panel, _, _ = make_component_panel(stored={"Vote": 3})
    await panel.settings.refresh()

    async def save_the_channel_then_fail() -> None:
        await panel.server.set_channel("Vote", 12)
        message = "the rest of the action failed"
        raise RuntimeError(message)

    with pytest.raises(RuntimeError, match="the rest of the action failed"), transaction():
        await save_the_channel_then_fail()

    assert panel.server.channel_id("Vote") == 3


async def test_changing_language_relocalizes_the_live_root(monkeypatch: pytest.MonkeyPatch) -> None:
    panel, _, message_root = make_component_panel()
    commit_render(message_root)
    original_localization = message_root.localization
    monkeypatch.setattr(
        settings_view,
        "localization_for",
        lambda locale: ui.text.Localization(
            locale, ("bot-settings-view-server-settings = Paramètres du serveur\nbot-settings-view-voting = Votes",)
        ),
    )

    with transaction():
        await panel.server.set_locale("zh-CN", message_root=message_root)
    view = commit_render(message_root)

    text = "\n".join(item.content for item in view.walk_children() if isinstance(item, discord.ui.TextDisplay))
    labels = [item.label for item in view.walk_children() if isinstance(item, discord.ui.Button)]
    assert "Paramètres du serveur" in text
    assert "Votes" in labels

    with transaction():
        assert await panel.edits.undo() is not None

    assert message_root.localization.locale == original_localization.locale


async def test_a_channel_change_can_be_undone() -> None:
    panel, settings, _ = make_component_panel(stored={"Vote": 3})
    await panel.settings.refresh()

    with transaction():
        await panel.server.set_channel("Vote", 12)
    assert panel.server.channel_id("Vote") == 12

    with transaction():
        assert await panel.edits.undo() is not None

    assert panel.server.channel_id("Vote") == 3
    # Undo must compensate through the service as well as restoring the panel's dictionary.
    assert settings.channel_writes[-1] == (GUILD_ID, "Vote", 3)


async def test_undo_is_refused_when_the_permission_was_revoked() -> None:
    panel, settings, _ = make_component_panel(stored={"Vote": 3})
    await panel.settings.refresh()
    with transaction():
        await panel.server.set_channel("Vote", 12)
    writes = len(settings.channel_writes)

    panel.settings.grants = grants(*EVERYTHING, current=False)
    with pytest.raises(AuthorizationError), transaction():
        await panel.edits.undo()

    assert len(settings.channel_writes) == writes
    assert panel.server.channel_id("Vote") == 12


async def test_diagnostics_rechecks_access_and_refreshes_settings() -> None:
    panel, settings, message_root = make_component_panel(stored={"Vote": 3})
    allowed = True

    async def authorize(node: PermissionNode) -> bool:
        return allowed and node == SETTINGS_SERVER_VIEW

    panel.settings.grants = Grants(frozenset(EVERYTHING), authorize)
    await message_root.send(delivered_to(message_harness()))

    async def navigate(destination: str) -> None:
        key = next(key for key in message_root.snapshot().handler_keys if key.endswith(destination))
        interaction = interaction_harness(user_id=1)
        interaction.client = make_layout_bot(application=bot_application())
        await message_root.dispatch(key, interaction, generation=message_root.generation)

    settings.stored["Vote"] = 13
    await navigate("diagnostics")
    assert panel.tabs is not None
    assert panel.tabs.machine_state.selected == "diagnostics"
    assert panel.diagnostics is not None
    assert panel.settings.snapshot is not None
    assert panel.settings.snapshot.voting_channel_id == 13
    items = list(commit_render(message_root).walk_children())
    assert len(items) <= 40
    assert [(item.label, item.style) for item in items if isinstance(item, discord.ui.Button)][:3] == [
        ("Server", discord.ButtonStyle.secondary),
        ("Voting", discord.ButtonStyle.secondary),
        ("Diagnostics", discord.ButtonStyle.primary),
    ]

    await navigate("voting")
    assert panel.tabs is not None
    assert panel.tabs.machine_state.selected == "voting"
    await navigate("server")
    assert panel.tabs is not None
    assert panel.tabs.machine_state.selected == "server"

    allowed = False
    settings.stored["Vote"] = 14
    await navigate("diagnostics")
    assert panel.tabs is not None
    assert panel.tabs.machine_state.selected == "server"
    assert panel.settings.snapshot.voting_channel_id == 13
