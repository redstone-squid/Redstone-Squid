"""Every document surface participates in the same allocation and delivery contract."""

from typing import Any

import pytest

import squid_ui as ui
import squid_ui.ext.html
import squid_ui.ext.slack
from squid_ui import scene
from squid_ui.ext.discord.planning.discord import classic_target, components_v2_target
from squid_ui.ext.discord.target_types import DiscordAdapter
from squid_ui.ext.slack.target_types import SlackAdapter
from squid_ui.planning import CompositionOptions, OccurrenceId, plan
from squid_ui.planning.composition import CertificateScope
from squid_ui.planning.pagination.navigation import default_nav
from squid_ui.planning.target import AdapterProfile, Target
from squid_ui.presentation_state import PresentationState
from tests.support.planning import retained_allocation


async def _ignore(_event: object) -> None: ...


DISCORD = AdapterProfile(DiscordAdapter, "conformance.discord", "1")
SLACK = AdapterProfile(SlackAdapter, "conformance.slack", "1")
TARGETS: list[Target[Any, Any, Any, Any]] = [
    components_v2_target(DISCORD),
    classic_target(DISCORD),
    squid_ui.ext.html.target(),
    squid_ui.ext.slack.message_target(adapter=SLACK),
    squid_ui.ext.slack.home_target(adapter=SLACK),
]


@pytest.mark.parametrize("target", TARGETS, ids=lambda target: target.id)
def test_independent_pages_preserve_content_and_reuse_delivered_allocation(target: Target[Any, Any, Any, Any]) -> None:
    document = ui.stack(
        *(
            ui.paginated(*(ui.paragraph(f"{key}{i}", key=str(i)) for i in range(2)), key=key, title=key)
            for key in ("left", "right")
        ),
        key="body",
    )
    left = OccurrenceId(("root", "body", "left"))
    right = OccurrenceId(("root", "body", "right"))
    options = CompositionOptions(automatic=True, partitions={left: (1, 2), right: (1, 2)})
    session = PresentationState()
    first = plan(document, target=target, composition=options, session=session, nav=default_nav)
    assert first.certificate is CertificateScope.FAMILY
    for a in range(2):
        for b in range(2):
            page = retained_allocation(first).select({left: a, right: b})
            wire = scene.Codec.dumps(page.scene)
            assert f"left{a}" in wire and f"right{b}" in wire
            assert f"left{1 - a}" not in wire and f"right{1 - b}" not in wire
    assert session.retained_composition is None
    session.apply_updates(first.session_updates)
    repeated = plan(document, target=target, composition=options, session=session, nav=default_nav)
    assert retained_allocation(repeated) is retained_allocation(first)
    assert repeated.metrics.work_used == 0


@pytest.mark.parametrize("target", TARGETS, ids=lambda target: target.id)
def test_images_and_choices_remain_bound_to_their_visible_page(target: Target[Any, Any, Any, Any]) -> None:
    node = ui.paginated(
        ui.figure(ui.media_item("https://example.invalid/image.png", description="A door"), caption="Image caption"),
        ui.choices(ui.choice("First", key="first"), ui.choice("Second", key="second"), key="choose", on_change=_ignore),
        key="r",
        title="R",
    )
    region = OccurrenceId(("root", "r"))
    result = plan(node, target=target, composition=CompositionOptions(automatic=True, partitions={region: (1, 2)}))
    assert result.certificate is CertificateScope.FAMILY
    first = retained_allocation(result).select({region: 0})
    second = retained_allocation(result).select({region: 1})
    assert "image.png" in scene.Codec.dumps(first.scene)
    assert "Image caption" in scene.Codec.dumps(first.scene)
    assert not first.bindings
    assert "image.png" not in scene.Codec.dumps(second.scene)
    assert "choose" in second.bindings
