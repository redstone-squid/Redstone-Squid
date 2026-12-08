"""Classic and Components V2 message roots share dispatch, access, and generation rules.

Parameterized tests exercise those rules through each target; target-specific tests
check the view and payload shapes.
"""

from typing import Any, override

import discord
import pytest

import squid_ui as sl
from squid_ui import Component
from squid_ui.authoring.semantic import Action, Actions, Article, Heading, Paragraph
from squid_ui.ext.discord import DISCORD_V1_DPY27, DISCORD_V2_DPY27, Everyone, MessageRoot, Owner
from squid_ui.ext.discord.messages.payload import MessageMode
from squid_ui.ext.discord.messages.root import AnyMessageRoot
from squid_ui.ext.discord.messages.wiring import ClassicMountedView
from squid_ui.ext.discord.target_types import ClassicTarget
from squid_ui.ext.discord.testing import (
    commit_classic_render,
    commit_render,
    delivered_to,
    interaction_harness,
    message_harness,
)
from squid_ui.interactions import ActionEvent

TARGETS = [pytest.param(DISCORD_V2_DPY27, id="v2"), pytest.param(DISCORD_V1_DPY27, id="classic")]


class Screen(Component[ClassicTarget]):
    presses: int = sl.state(0)

    @override
    def render(self):
        async def press(event: ActionEvent) -> None:
            self.presses += 1

        return [
            Article(Heading("Piston door"), (Paragraph(f"pressed {self.presses}"),)),
            Actions(
                (Action("press", "Press", press), sl.link("Docs", "https://example.org", key="docs")), key="controls"
            ),
        ]


def message_root_for(target, **options) -> AnyMessageRoot:
    return MessageRoot(Screen(), target=target, access=Everyone(), **options)


def message_for(target) -> Any:
    """A sent message already in the mode this target writes, as Discord would report it."""
    return message_harness(components_v2=target is DISCORD_V2_DPY27)


def render_for(target, message_root: AnyMessageRoot):
    """Commit a render through whichever helper this target's view type calls for."""
    return commit_render(message_root) if target is DISCORD_V2_DPY27 else commit_classic_render(message_root)


def interaction_for(target, **options) -> Any:
    """An interaction arriving from a message in the mode this target writes."""
    return interaction_harness(components_v2=target is DISCORD_V2_DPY27, **options)


class TestViewType:
    def test_a_classic_message_root_builds_a_plain_view(self) -> None:
        """Not a LayoutView: an ActionRow-only one would flag the message V2 irreversibly."""
        view = commit_classic_render(message_root_for(DISCORD_V1_DPY27))

        assert isinstance(view, ClassicMountedView)
        assert not isinstance(view, discord.ui.LayoutView)
        assert view.has_components_v2() is False


class TestPresentation:
    def test_the_committed_presentation_carries_the_embeds(self) -> None:
        message_root = message_root_for(DISCORD_V1_DPY27)
        message_root._presenter.stage_view()
        candidate = message_root._presenter.publication.pending
        assert candidate is not None and candidate.drawn is not None

        assert candidate.drawn[0].payload.mode is MessageMode.CLASSIC
        assert candidate.drawn[0].payload.embeds[0].title == "Piston door"

    def test_a_v2_message_root_delivers_a_layout_and_no_embeds(self) -> None:
        message_root = message_root_for(DISCORD_V2_DPY27)
        message_root._presenter.stage_view()
        candidate = message_root._presenter.publication.pending
        assert candidate is not None and candidate.drawn is not None

        assert candidate.drawn[0].payload.mode is MessageMode.COMPONENTS_V2
        assert candidate.drawn[0].payload.embeds == ()


@pytest.mark.parametrize("target", TARGETS)
class TestSharedContracts:
    """Exercise the same lifecycle assertions against both Discord targets."""

    def test_controls_carry_generation_qualified_custom_ids(self, target) -> None:
        message_root = message_root_for(target)
        view = render_for(target, message_root)
        ids = _control_ids(view)

        assert ids
        assert all(custom_id.startswith(f"ctl:{message_root.id}:") for custom_id in ids)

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

    def test_the_message_root_keeps_one_target_for_its_life(self, target) -> None:
        message_root = message_root_for(target)

        assert message_root.target is target
        render_for(target, message_root)
        assert message_root.target is target

    async def test_finishing_keeps_url_buttons_available(self, target) -> None:
        message = message_for(target)
        message_root = message_root_for(target)
        await message_root.send(delivered_to(message))

        await message_root.finish()

        view = message.edits[-1].kwargs["view"]
        buttons = {item.label: item.disabled for item in view.walk_children() if isinstance(item, discord.ui.Button)}
        assert buttons == {"Press": True, "Docs": False}

    async def test_a_finished_message_root_stops_its_view(self, target) -> None:
        message_root = message_root_for(target)
        view = render_for(target, message_root)

        assert view.is_finished() is False
        await message_root.finish()
        assert view.is_finished() is True


def _screen(message_root: AnyMessageRoot) -> Screen:
    component = message_root.component
    assert isinstance(component, Screen)
    return component


def _control_ids(view) -> list[str]:
    """Every custom id a mounted view drew, whichever component vocabulary it used."""
    children = view.walk_children() if isinstance(view, discord.ui.LayoutView) else view.children
    return [custom_id for item in children if isinstance(custom_id := getattr(item, "custom_id", None), str)]
