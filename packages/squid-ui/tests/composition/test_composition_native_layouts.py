"""Native V2 layouts keep exact sections and page their enclosing panels."""

import pytest

import squid_ui as sl
from squid_ui.ext.discord import scene as discord_scene
from squid_ui.ext.discord.limits import V2Limits
from squid_ui.ext.discord.planning.discord import components_v2_target
from squid_ui.ext.discord.primitives import nodes as native
from squid_ui.ext.discord.target_types import DiscordAdapter
from squid_ui.planning import CompositionOptions, OccurrenceId, plan
from squid_ui.planning.composition import CertificateScope
from squid_ui.planning.errors import CompositionInfeasibleError
from squid_ui.planning.target import AdapterProfile
from tests.support.planning import retained_allocation

ADAPTER = AdapterProfile(DiscordAdapter, "native-layout.discord", "1")
TARGET = components_v2_target(ADAPTER)


async def untouched(event: sl.PressEvent) -> None:
    pytest.fail("planning invoked a callback")


def test_panel_continuations_preserve_metadata_and_only_bind_visible_accessories() -> None:
    panel = native.Panel(
        tuple(
            native.Section((native.Text(str(index)),), native.Button("Open", untouched, str(index)))
            for index in range(2)
        ),
        accent=0x123456,
        spoiler=True,
    )
    identity = OccurrenceId(("root", "r"))
    result = plan(
        sl.paginated(panel, key="r", title="R"),
        target=TARGET,
        composition=CompositionOptions(automatic=True, partitions={identity: (1, 2)}),
    )
    assert result.certificate is CertificateScope.FAMILY
    for index in range(2):
        page = retained_allocation(result).select({identity: index})
        rendered = next(node for node in page.scene.body.children if isinstance(node, discord_scene.Panel))
        assert rendered.accent == panel.accent and rendered.spoiler
        assert len(rendered.children) == 1 and isinstance(rendered.children[0], discord_scene.Section)
        assert set(page.bindings) == {str(index)}


def test_section_cannot_be_split_to_evade_component_limits() -> None:
    node = native.Section((native.Text("Body"),), native.Button("Open", untouched, "open"))
    with pytest.raises(CompositionInfeasibleError):
        plan(
            sl.paginated(node, key="r", title="R"),
            target=components_v2_target(ADAPTER, limits=V2Limits(total_components=2)),
        )
