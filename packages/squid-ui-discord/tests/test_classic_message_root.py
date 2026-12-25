"""Classic and Components V2 message roots share dispatch, access, and generation rules.

Parameterized tests exercise those rules through each target; target-specific tests
check the view and payload shapes.
"""

from typing import Any, override

import discord
import pytest

import squid_ui as ui
from squid_ui import Component
from squid_ui.authoring.semantic import Action, Actions, Article, Heading, Paragraph, Press
from squid_ui.ext.discord import DISCORD_V1_DPY27, DISCORD_V2_DPY27, Everyone, MessageRoot, Owner
from squid_ui.ext.discord.messages.root import AnyMessageRoot
from squid_ui.ext.discord.target_types import ClassicTarget
from squid_ui.ext.discord.testing import (
    delivered_to,
    interaction_harness,
    message_harness,
)
from squid_ui.interactions import ActionEvent

TARGETS = [pytest.param(DISCORD_V2_DPY27, id="v2"), pytest.param(DISCORD_V1_DPY27, id="classic")]


class Screen(Component[ClassicTarget]):
    presses: int = ui.state(0)

    @override
    def render(self):
        async def press(event: ActionEvent) -> None:
            self.presses += 1

        return [
            Article(Heading("Piston door"), (Paragraph(f"pressed {self.presses}"),)),
            Actions(
                (Action("press", "Press", Press(press)), ui.link("Docs", "https://example.org", key="docs")),
                key="controls",
            ),
        ]


def message_root_for(target, **options) -> AnyMessageRoot:
    return MessageRoot(Screen(), target=target, access=Everyone(), **options)


def message_for(target) -> Any:
    """A sent message already in the mode this target writes, as Discord would report it."""
    return message_harness(components_v2=target is DISCORD_V2_DPY27)


def interaction_for(target, **options) -> Any:
    """An interaction arriving from a message in the mode this target writes."""
    return interaction_harness(components_v2=target is DISCORD_V2_DPY27, **options)


@pytest.mark.parametrize("target", TARGETS)
class TestSharedContracts:
    """Exercise the same lifecycle assertions against both Discord targets."""

    async def test_a_press_reaches_the_component(self, target) -> None:
        message_root = message_root_for(target)
        await message_root.send(delivered_to(message_for(target)))
        key = _control_ids(message_root._presenter.publication.view)[0].rsplit(":", 1)[-1]

        await message_root.dispatch(key, interaction_for(target), generation=message_root.generation)

        assert _screen(message_root).presses == 1

    async def test_a_stale_generation_is_refused(self, target) -> None:
        message_root = message_root_for(target)
        await message_root.send(delivered_to(message_for(target)))
        key = _control_ids(message_root._presenter.publication.view)[0].rsplit(":", 1)[-1]

        await message_root.dispatch(key, interaction_for(target), generation=message_root.generation - 1)

        assert _screen(message_root).presses == 0

    async def test_access_refuses_someone_elses_control(self, target) -> None:
        message_root = MessageRoot(Screen(), target=target, access=Owner(1))
        await message_root.send(delivered_to(message_for(target)))
        key = _control_ids(message_root._presenter.publication.view)[0].rsplit(":", 1)[-1]

        await message_root.dispatch(key, interaction_for(target, user_id=2), generation=message_root.generation)

        assert _screen(message_root).presses == 0


def _screen(message_root: AnyMessageRoot) -> Screen:
    component = message_root.component
    assert isinstance(component, Screen)
    return component


def _control_ids(view) -> list[str]:
    """Every custom id a mounted view drew, whichever component vocabulary it used."""
    children = view.walk_children() if isinstance(view, discord.ui.LayoutView) else view.children
    return [custom_id for item in children if isinstance(custom_id := getattr(item, "custom_id", None), str)]
