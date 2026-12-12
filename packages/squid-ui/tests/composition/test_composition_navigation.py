"""Destination ownership stays independent of layout page coordinates."""

from dataclasses import replace
from typing import Any

import pytest

import squid_ui as sl
import squid_ui.ext.html
import squid_ui.ext.slack
from squid_ui import scene
from squid_ui.authoring.semantic import NavigationDisplay
from squid_ui.ext.discord.planning.discord import classic_target, components_v2_target
from squid_ui.ext.discord.target_types import DiscordAdapter
from squid_ui.ext.slack.target_types import SlackAdapter
from squid_ui.planning import CompositionOptions, OccurrenceId, plan
from squid_ui.planning.composition import CertificateScope
from squid_ui.planning.target import AdapterProfile, Target
from squid_ui.presentation_state import PresentationState
from tests.support.planning import retained_allocation

DISCORD = AdapterProfile(DiscordAdapter, "navigation.discord", "1")
SLACK = AdapterProfile(SlackAdapter, "navigation.slack", "1")
TARGETS: list[Target[Any, Any, Any, Any]] = [
    components_v2_target(DISCORD),
    classic_target(DISCORD),
    squid_ui.ext.html.target(),
    squid_ui.ext.slack.message_target(adapter=SLACK),
    squid_ui.ext.slack.home_target(adapter=SLACK),
]


@pytest.mark.parametrize("target", TARGETS, ids=lambda target: target.id)
def test_destination_pages_are_independent_of_content_pages(target: Target[Any, Any, Any, Any]) -> None:
    session = PresentationState()
    node = sl.stack(
        sl.paginated(sl.paragraph("first body", key="a"), sl.paragraph("second body", key="b"), key="r", title="R"),
        sl.navigation(
            *(sl.nav_option(f"Destination {index}", key=str(index)) for index in range(4)),
            key="destinations",
            display=NavigationDisplay.GROUPED,
        ),
        key="body",
    )
    outer, navigation = OccurrenceId(("root", "body", "r")), OccurrenceId(("root", "body", "destinations"))
    options = CompositionOptions(automatic=True, partitions={outer: (1, 2), navigation: (2, 4)})
    first = plan(node, target=target, composition=options, session=session)
    assert first.certificate is CertificateScope.FAMILY
    for body_page in range(2):
        for nav_page in range(2):
            wire = scene.Codec.dumps(retained_allocation(first).select({outer: body_page, navigation: nav_page}).scene)
            assert ("first body" if body_page == 0 else "second body") in wire
            for index in range(4):
                assert (f"Destination {index}" in wire) == (index // 2 == nav_page)
    assert not session.node_values


@pytest.mark.parametrize("target", [*TARGETS[:2], *TARGETS[3:]], ids=lambda target: target.id)
def test_grouped_navigation_paginates_at_the_native_option_limit(target: Target[Any, Any, Any, Any]) -> None:
    node = sl.navigation(
        *(sl.nav_option(f"Destination {index}", key=str(index)) for index in range(5)),
        key="destinations",
        display=NavigationDisplay.GROUPED,
    )
    limited = replace(
        target, limits=replace(target.limits, components=replace(target.limits.components, select_options=2))
    )
    result = plan(node, target=limited)
    assert result.certificate is CertificateScope.FAMILY
    assert result.scene.pagers[0].pages == 3
    assert "__cursor_next.destinations.destinations" in result.bindings
