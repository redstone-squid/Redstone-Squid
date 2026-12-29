"""Optional content loses only its own sources and respects authored importance."""

from typing import Any

import pytest

import squid_ui as ui
import squid_ui.ext.html
import squid_ui.ext.slack
from squid_ui import scene
from squid_ui.ext.discord.limits import V2Limits
from squid_ui.ext.discord.planning.discord import classic_target, components_v2_target
from squid_ui.ext.discord.target_types import DiscordAdapter
from squid_ui.ext.slack.target_types import SlackAdapter
from squid_ui.paths import Wrapped
from squid_ui.planning import CompositionOptions, OccurrenceId, plan
from squid_ui.planning.composition import CertificateScope
from squid_ui.planning.errors import CompositionInfeasibleError
from squid_ui.planning.target import AdapterProfile, Target
from tests.support.planning import retained_allocation

DISCORD = AdapterProfile(DiscordAdapter, "optional.discord", "1")
SLACK = AdapterProfile(SlackAdapter, "optional.slack", "1")
TARGETS: list[Target[Any, Any, Any, Any]] = [
    components_v2_target(DISCORD),
    classic_target(DISCORD),
    squid_ui.ext.html.target(),
    squid_ui.ext.slack.message(adapter=SLACK),
    squid_ui.ext.slack.home(adapter=SLACK),
]


async def untouched(event: ui.PressEvent) -> None:
    pytest.fail("planning invoked optional content")


@pytest.mark.parametrize("target", TARGETS, ids=lambda target: target.id)
def test_explicit_omission_reports_sources_and_removes_bindings(target: Target[Any, Any, Any, Any]) -> None:
    node = ui.stack(
        ui.paragraph("Required", key="required"),
        ui.stack(
            ui.paragraph("Optional body", key="body"),
            ui.actions(ui.action("Optional action", untouched, key="action"), key="actions", overflow="menu"),
            key="extra",
        ).optional(),
        key="root",
    )
    options = CompositionOptions(automatic=True, selections={OccurrenceId(("root", "root", Wrapped("extra"))): "omit"})
    result = plan(node, target=target, composition=options)
    assert "Required" in scene.Codec.dumps(result.scene)
    assert "Optional" not in scene.Codec.dumps(result.scene)
    assert not result.bindings
    effects = [event for event in result.report.events if event.code == "composition.effect"]
    assert len(effects) == 2
    assert all(event.message == "Omission" for event in effects)
    with pytest.raises(CompositionInfeasibleError):
        plan(node, target=target, composition=options, strict=True)


def test_lossless_pagination_precedes_omission() -> None:
    node = ui.paginated(
        ui.paragraph("Keep", key="required"),
        ui.paragraph("Also", key="also"),
        ui.paragraph("Extra", key="extra").optional(),
        key="r",
        title="R",
    )
    result = plan(node, target=components_v2_target(DISCORD, limits=V2Limits(total_components=2)))
    assert result.certificate is CertificateScope.FAMILY
    region = OccurrenceId(("root", "r"))
    pages = [retained_allocation(result).select({region: index}) for index in range(3)]
    assert "Keep" in scene.Codec.dumps(pages[0].scene)
    assert "Also" in scene.Codec.dumps(pages[1].scene)
    assert "Extra" in scene.Codec.dumps(pages[2].scene)
    assert all(not any(event.code == "composition.effect" for event in page.report.events) for page in pages)
