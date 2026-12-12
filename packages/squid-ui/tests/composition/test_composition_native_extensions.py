"""Opaque native items must declare and independently validate their composition."""

from dataclasses import dataclass, replace

import pytest

import squid_ui as sl
from squid_ui import scene
from squid_ui.content.assets import Asset
from squid_ui.errors import DrawInvariantError
from squid_ui.ext.discord import scene as discord_scene
from squid_ui.ext.discord.planning.discord import classic_target, components_v2_target
from squid_ui.ext.discord.planning.native_extensions import NativeComposition, NativePlacement
from squid_ui.ext.discord.primitives import nodes as native
from squid_ui.ext.discord.target_types import DiscordAdapter
from squid_ui.planning import AtomicContract, plan
from squid_ui.planning.composition import CertificateScope, PlanningContext, ResourceIdentity, SharedUse
from squid_ui.planning.resources import ResourceCost
from squid_ui.planning.target import AdapterProfile, PreparedExtension
from squid_ui.target_types import Axis, ExtensionKind

ADAPTER = AdapterProfile(DiscordAdapter, "composition.extensions", "1")
KIND = ExtensionKind[str, object]("test.badge")


def measure(node: discord_scene.Extension, resource: object, context: PlanningContext) -> ResourceCost:
    assert node.kind == KIND.name
    assert isinstance(resource, str)
    return ResourceCost({Axis.COMPONENTS: 1, Axis.DISPLAY_TEXT: len(resource)})


def badge(
    label: str,
    *,
    placements: frozenset[NativePlacement] = frozenset({"root", "panel"}),
    asset: Asset | None = None,
) -> native.RawItem:
    uses = (
        (SharedUse(ResourceIdentity("attachment", asset.key), asset, ResourceCost({Axis.ATTACHMENTS: 1})),)
        if asset
        else ()
    )
    return native.RawItem(
        lambda: label,
        text_cost=len(label),
        kind=KIND.name,
        composition=NativeComposition(
            AtomicContract(
                ResourceCost({Axis.COMPONENTS: 1, Axis.DISPLAY_TEXT: len(label)}),
                {use.identity: use.cost for use in uses},
            ),
            measure,
            placements,
            (label,),
            uses,
        ),
    )


@dataclass(frozen=True)
class BadgeAdapter:
    def prepare(self, payload: str) -> PreparedExtension[object]:
        return PreparedExtension(ResourceCost({Axis.COMPONENTS: 1, Axis.DISPLAY_TEXT: len(payload)}), {}, payload)

    def compose(self, payload: str, *, context: PlanningContext) -> native.RawItem:
        return badge(payload)


def test_registered_extension_participates_in_regions_and_delivers_its_resource() -> None:
    target = components_v2_target(replace(ADAPTER, extensions={KIND.name: BadgeAdapter()}))
    node = native.Extension(KIND, 1, "Ready", native.Text("Ready"))
    result = plan(sl.paginated(node, key="r", title="R"), target=target)
    assert result.certificate is CertificateScope.FAMILY
    extension = result.scene.body.children[0]
    assert isinstance(extension, discord_scene.Extension)
    resource_key = extension.payload["resource"]
    assert isinstance(resource_key, str)
    assert result.resources[ResourceIdentity("native", resource_key)] == "Ready"
    assert extension.version == 1
    assert result.cost.get(Axis.DISPLAY_TEXT) == 5


def test_extension_uses_its_authored_fallback_without_a_native_adapter() -> None:
    node = native.Extension(KIND, 1, "Ready", native.Text("Portable"))
    result = plan(sl.paginated(node, key="r", title="R"), target=classic_target(ADAPTER))
    assert result.certificate is CertificateScope.FAMILY
    assert "Portable" in scene.Codec.dumps(result.scene)


def test_opaque_cost_is_checked_against_independent_native_measurement() -> None:
    node = badge("Ready")
    node = replace(node, factory=lambda: "longer than the declared text")
    with pytest.raises(DrawInvariantError, match="independent measurement"):
        plan(sl.paginated(node, key="r", title="R"), target=components_v2_target(ADAPTER))
