"""Stateful controls must keep their action keys across targets."""

from collections.abc import Callable
from typing import Any

import squid_ui as sl
import squid_ui.ext.html
import squid_ui.ext.slack
from squid_ui.ext.discord.planning.discord import classic_target, components_v2_target
from squid_ui.ext.discord.target_types import DiscordAdapter
from squid_ui.ext.slack.target_types import SlackAdapter
from squid_ui.planning.target import AdapterProfile


async def _ignore(_event: object) -> None: ...


_TARGETS: dict[str, Callable[[], Any]] = {
    "html": lambda: squid_ui.ext.html.target(),
    "discord-v2": lambda: components_v2_target(AdapterProfile(DiscordAdapter, "conformance", ">=1")),
    "discord-classic": lambda: classic_target(AdapterProfile(DiscordAdapter, "conformance", ">=1")),
    "slack-message": lambda: squid_ui.ext.slack.message_target(
        adapter=AdapterProfile(SlackAdapter, "conformance", ">=1")
    ),
    "slack-home": lambda: squid_ui.ext.slack.home_target(adapter=AdapterProfile(SlackAdapter, "conformance", ">=1")),
}


def test_stateful_nodes_bind_the_same_action_keys_on_every_target() -> None:
    document = (
        sl.details("More", sl.paragraph("hidden"), key="details"),
        sl.toggle("Notify", key="toggle", on_change=_ignore),
        sl.navigation(sl.nav_option("Home", key="home"), sl.nav_option("Away", key="away"), key="nav"),
    )
    bindings = {name: set(sl.planning.plan(document, target=make()).bindings) for name, make in _TARGETS.items()}
    first, *rest = bindings.values()
    assert first and all(current == first for current in rest), bindings
