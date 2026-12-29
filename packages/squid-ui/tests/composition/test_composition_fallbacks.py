"""Legacy replacement permission is explicit loss unless equivalence is declared."""

from dataclasses import replace
from typing import Any

import pytest

import squid_ui as ui
import squid_ui.ext.html
import squid_ui.ext.slack
from squid_ui import scene
from squid_ui.ext.discord.limits import ClassicLimits, V2Limits
from squid_ui.ext.discord.planning.discord import classic_target, components_v2_target
from squid_ui.ext.discord.target_types import DiscordAdapter
from squid_ui.ext.slack.target_types import SlackAdapter
from squid_ui.paths import Position
from squid_ui.planning import CompositionOptions, OccurrenceId, plan
from squid_ui.planning.composition import CertificateScope
from squid_ui.planning.errors import CompositionInfeasibleError
from squid_ui.planning.target import AdapterProfile, Target
from squid_ui.presentation_state import PresentationState
from squid_ui.target_types import Axis
from tests.support.planning import retained_allocation

DISCORD = AdapterProfile(DiscordAdapter, "fallback.discord", "1")
SLACK = AdapterProfile(SlackAdapter, "fallback.slack", "1")
TARGETS: list[Target[Any, Any, Any, Any]] = [
    components_v2_target(DISCORD),
    classic_target(DISCORD),
    squid_ui.ext.html.target(),
    squid_ui.ext.slack.message(adapter=SLACK),
    squid_ui.ext.slack.home(adapter=SLACK),
]
SMALL_TARGETS = [
    components_v2_target(DISCORD, limits=V2Limits(total_components=1)),
    classic_target(DISCORD, limits=ClassicLimits(content=4)),
    *(replace(target, limits=replace(target.limits, blocks=1)) for target in TARGETS[3:]),
]


@pytest.mark.parametrize("target", SMALL_TARGETS, ids=lambda target: target.id)
def test_pressure_chooses_the_first_fitting_authored_replacement(target: Target[Any, Any, Any, Any]) -> None:
    node = ui.fallback(ui.stack(ui.paragraph("Long"), ui.paragraph("Body")), ui.paragraph("Tiny"), ui.paragraph("X"))
    result = plan(node, target=target)
    assert "Tiny" in scene.Codec.dumps(result.scene)
    assert any(event.message == "Replacement" for event in result.report.events)
    with pytest.raises(CompositionInfeasibleError):
        plan(node, target=target, strict=True)


@pytest.mark.parametrize("target", TARGETS, ids=lambda target: target.id)
def test_unselected_fallback_never_publishes_callbacks(target: Target[Any, Any, Any, Any]) -> None:
    async def primary(event: ui.PressEvent) -> None:
        pass

    async def replacement(event: ui.PressEvent) -> None:
        pass

    node = ui.fallback(
        ui.actions(ui.action("Primary", primary, key="action"), key="actions", overflow="menu"),
        ui.actions(ui.action("Alternate", replacement, key="action"), key="actions", overflow="menu"),
    )
    options = CompositionOptions(
        automatic=True, selections={OccurrenceId(("root", Position("fallbackcontent", 0))): "fallback-1"}
    )
    session = PresentationState()
    full = plan(node, target=target, session=session)
    session.apply_updates(full.session_updates)
    changed = plan(node, target=target, session=session, composition=options)
    assert len(full.bindings) == len(changed.bindings) == 1
    assert next(iter(full.bindings.values())).handler is primary
    assert next(iter(changed.bindings.values())).handler is replacement
    assert retained_allocation(full) is not retained_allocation(changed)


def test_many_field_ladders_find_a_certificate_within_the_work_budget() -> None:
    node = ui.fields(
        *(ui.field(f"Field {index}", "x" * 400, key=str(index), fallbacks=("short",)) for index in range(20))
    )
    result = plan(node, target=TARGETS[0])
    assert result.report.search is not None
    assert result.metrics.work_used <= result.report.search.work_limit
    wire = scene.Codec.dumps(result.scene)
    assert all(f"Field {index}:" in wire for index in range(20))
    assert result.cost.get(Axis.DISPLAY_TEXT) <= 4000
    assert result.certificate is CertificateScope.FAMILY
