"""Registered component factories restore message roots against their recorded target profile."""

import re
from typing import Any, override

import pytest

import squid_ui as ui
import squid_ui.ext.discord
import squid_ui.ext.discord.durability
from squid_ui.errors import LayoutInvariantError
from squid_ui.ext.discord import DISCORD_V1_DPY27, DISCORD_V2_DPY27, Everyone, MessageRoot
from squid_ui.ext.discord.durability import ComponentRegistry
from squid_ui.ext.discord.limits import ClassicLimits
from squid_ui.ext.discord.target import TargetRegistry, classic
from squid_ui.ext.discord.testing import commit_classic_render, commit_render
from squid_ui.planning import Target


class Screen(ui.Component[ui.RenderTarget]):
    count: int = ui.state(0)

    @override
    def render(self):
        return ui.paragraph(f"count {self.count}")


def registry() -> ComponentRegistry:
    components = ComponentRegistry()
    components.register_component("screen", version=1, factory=Screen)
    return components


def captured(target: Target):
    components = registry()
    message_root = MessageRoot(Screen(), target=target, access=Everyone())
    commit(target, message_root)
    return components, components.capture(message_root, "screen")


def commit(target: Target, message_root: MessageRoot[Any, Any]) -> None:
    if target.id == DISCORD_V2_DPY27.id:
        commit_render(message_root)
    else:
        commit_classic_render(message_root)


class TestRecovery:
    @pytest.mark.parametrize("target", [DISCORD_V2_DPY27, DISCORD_V1_DPY27])
    def test_recovery_rebuilds_the_message_root_against_the_recorded_target(self, target) -> None:
        components, snapshot = captured(target)

        restored = components.restore(snapshot, access=Everyone())

        assert restored.target is target

    def test_an_unregistered_target_is_refused_by_name(self) -> None:
        components, snapshot = captured(DISCORD_V1_DPY27)
        empty = TargetRegistry(builtins=False)

        expected = re.escape("no target registered for 'discord.components-v1+discord.py'")
        with pytest.raises(LayoutInvariantError, match=expected):
            components.restore(snapshot, targets=empty, access=Everyone())

    def test_a_changed_profile_is_refused_rather_than_silently_substituted(self) -> None:
        """Rebuilding against different budgets would make the stored render legal by luck."""
        components, snapshot = captured(DISCORD_V1_DPY27)
        drifted = TargetRegistry(classic(limits=ClassicLimits(embed_count=2)), builtins=False)

        with pytest.raises(LayoutInvariantError, match="no longer matches the profile"):
            components.restore(snapshot, targets=drifted, access=Everyone())

    def test_a_custom_target_recovers_once_it_is_registered(self) -> None:
        custom = classic(limits=ClassicLimits(embed_count=2))
        components = registry()
        message_root = MessageRoot(Screen(), target=custom, access=Everyone())
        commit(custom, message_root)
        snapshot = components.capture(message_root, "screen")
        targets = TargetRegistry(custom, builtins=False)

        restored = components.restore(snapshot, targets=targets, access=Everyone())

        assert restored.target is custom
