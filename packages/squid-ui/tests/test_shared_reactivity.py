"""How a render finds the shared cells it read, and how a change reaches the bus."""

from typing import override

import pytest

from squid_reactivity import transaction
from squid_reactivity.subscriptions import Subscriptions
from squid_reactivity.topics import CellAddress, LocalTopicBus
from squid_ui import Component, Reactive, state
from squid_ui.ext.discord.primitives import Text
from squid_ui.ext.discord.target_types import DiscordTarget
from squid_ui.runtime.expansion import render_component_tree


class Preferences(Reactive):
    theme: str = state("system")
    locale: str = state("en")


@pytest.fixture
def bus() -> LocalTopicBus:
    return LocalTopicBus()


@pytest.fixture
def preferences(bus: LocalTopicBus) -> Preferences:
    return Preferences()


def address(preferences: Preferences, name: str) -> CellAddress:
    return CellAddress(preferences, name)


class Panel(Component[DiscordTarget]):
    preferences: Preferences
    show_locale: bool = state(False)

    @override
    def render(self) -> Text:
        if self.show_locale:
            return Text(f"{self.preferences.theme} {self.preferences.locale}")
        return Text(self.preferences.theme)


def test_a_dropped_conditional_read_stops_being_observed(preferences: Preferences) -> None:
    panel = Panel(preferences)
    panel.show_locale = True
    assert set(render_component_tree(panel).observations) == {
        CellAddress(panel, "show_locale"),
        CellAddress(panel, "preferences"),
        address(preferences, "theme"),
        address(preferences, "locale"),
    }
    panel.show_locale = False
    assert render_component_tree(panel).observations == (
        CellAddress(panel, "show_locale"),
        CellAddress(panel, "preferences"),
        address(preferences, "theme"),
    )


def test_a_write_during_a_render_raises(preferences: Preferences) -> None:
    class Writes(Component[DiscordTarget]):
        @override
        def render(self) -> Text:
            preferences.theme = "dark"
            return Text("never")

    with pytest.raises(RuntimeError, match="factory="):
        render_component_tree(Writes())
    assert preferences.theme == "system"


async def test_a_commit_publishes_once_to_every_subscriber(bus: LocalTopicBus, preferences: Preferences) -> None:
    seen: list[object] = []

    def subscriber(topic: object) -> None:
        seen.append(topic)

    subscriptions = [Subscriptions(subscriber) for _ in range(2)]
    for subscription in subscriptions:
        subscription.stage([address(preferences, "theme")])
        subscription.commit()
    with transaction():
        preferences.theme = "dark"
        preferences.theme = "light"
    assert seen == [address(preferences, "theme")] * 2, "one coalesced delivery per subscriber"


async def test_a_rolled_back_action_publishes_nothing(bus: LocalTopicBus, preferences: Preferences) -> None:
    seen: list[object] = []

    def subscriber(topic: object) -> None:
        seen.append(topic)

    subscription = Subscriptions(subscriber)
    subscription.stage([address(preferences, "theme")])
    subscription.commit()
    with pytest.raises(RuntimeError, match="no"), transaction():
        preferences.theme = "dark"
        message = "no"
        raise RuntimeError(message)
    assert seen == []
