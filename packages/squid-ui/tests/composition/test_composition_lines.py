"""Static line collections preserve complete entries unless their policy allows loss."""

from typing import Any

import pytest

import squid_ui as ui
from squid_ui import scene
from squid_ui.chrome import Chrome
from squid_ui.ext.discord import scene as discord_scene
from squid_ui.ext.discord.limits import ClassicLimits, V2Limits
from squid_ui.ext.discord.planning.discord import classic_target, components_v2_target
from squid_ui.ext.discord.primitives import nodes as native
from squid_ui.ext.discord.target_types import DiscordAdapter
from squid_ui.planning import CompositionOptions, OccurrenceId, plan
from squid_ui.planning.composition import CertificateScope
from squid_ui.planning.errors import CompositionInfeasibleError
from squid_ui.planning.target import AdapterProfile, Target
from tests.support.planning import retained_allocation

ADAPTER = AdapterProfile(DiscordAdapter, "native-lines.discord", "1")
TARGETS: list[Target[Any, Any, Any, Any]] = [
    components_v2_target(ADAPTER, limits=V2Limits(total_text=10)),
    classic_target(ADAPTER, limits=ClassicLimits(content=10)),
]
AUTOMATIC = CompositionOptions(automatic=True)


@pytest.mark.parametrize("target", TARGETS, ids=lambda target: target.id)
def test_spill_reports_whole_omitted_entries_and_reserves_its_notice(target: Target[Any, Any, Any, Any]) -> None:
    node = native.Lines(("first", "second", "third"), keys=("one", "two", "three")).spill()
    result = plan(node, target=target, composition=AUTOMATIC, chrome=Chrome(and_n_more=lambda count: f"+{count}"))
    assert "first\\n+2" in scene.Codec.dumps(result.scene)
    assert [event.message for event in result.report.events] == ["Omission", "Omission"]
    assert {event.path.split("/")[-1] for event in result.report.events} == {"two", "three"}
    with pytest.raises(CompositionInfeasibleError):
        plan(node, target=target, composition=AUTOMATIC, strict=True)


def test_region_pagination_precedes_static_spill_and_preserves_entry_order() -> None:
    entries = tuple(f"entry-{index}" for index in range(6))
    result = plan(
        ui.paginated(native.Lines(entries), key="r", title="R"),
        target=components_v2_target(ADAPTER, limits=V2Limits(total_text=35)),
    )
    assert result.certificate is CertificateScope.FAMILY
    identity = next(iter(retained_allocation(result).regions))
    reconstructed: list[str] = []
    for index in range(len(retained_allocation(result).regions[identity].cuts)):
        page = result.for_page({identity: index})
        assert not page.report.events
        reconstructed.extend(
            line
            for node in page.scene.body.children
            if isinstance(node, discord_scene.Text)
            for line in node.content.splitlines()
            if line.startswith("entry-")
        )
    assert tuple(reconstructed) == entries


def test_flowing_list_splits_its_section_and_repeats_heading_and_footer() -> None:
    section = ui.section(
        ui.bullets(*(f"entry-{index}" for index in range(4)), key="entries", flows=True),
        title="Slot",
        footer=(ui.paragraph("Closing"),),
    )
    identity = OccurrenceId(("root", "r"))
    result = plan(
        ui.paginated(section, key="r", title="R"),
        target=components_v2_target(ADAPTER),
        strict=True,
        composition=CompositionOptions(automatic=True, partitions={identity: (2, 4)}),
    )
    for index in range(2):
        wire = scene.Codec.dumps(result.for_page({identity: index}).scene)
        assert "Slot" in wire and "Closing" in wire
        assert f"entry-{index * 2}" in wire and f"entry-{(1 - index) * 2}" not in wire
    with pytest.raises(ValueError, match="flowing list"):
        ui.bullets("one", key="entries", flows=True, page_size=1)
