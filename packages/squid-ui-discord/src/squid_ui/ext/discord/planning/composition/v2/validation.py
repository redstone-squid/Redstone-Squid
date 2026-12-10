"""Certify component placement and resource accounting on the built scene."""

from datetime import datetime

from squid_ui.content.assets import Asset
from squid_ui.content.temporal import ZonedDateTime
from squid_ui.errors import DrawInvariantError
from squid_ui.ext.discord import scene
from squid_ui.ext.discord.capabilities import DiscordCapability
from squid_ui.ext.discord.limits import V2Limits
from squid_ui.ext.discord.planning.composition.constraints import select_violations
from squid_ui.ext.discord.planning.native_extensions import NativeComposition, NativePlacement
from squid_ui.planning.composition import (
    Evaluation,
    OccurrenceId,
    PlanningContext,
    ResourceIdentity,
)
from squid_ui.planning.resources import ResourceCost
from squid_ui.target_types import Axis


def validate_scene(
    limits: V2Limits,
    body: scene.ComponentsV2,
    expected: Evaluation[object, scene.ComponentsV2],
    context: PlanningContext,
) -> None:
    texts: list[str] = []
    assets: set[str] = {asset.key for asset in context.assets}
    components = 0

    def visit(node: scene.Node, *, in_panel: bool, slot: NativePlacement = "root") -> None:
        nonlocal components
        context.work.consume()
        components += 1
        match node:
            case scene.Extension():
                key = node.payload.get("resource")
                native = expected.validation.get(key) if isinstance(key, str) else None
                resource = (
                    expected.resources.uses.get(ResourceIdentity("native", key)) if isinstance(key, str) else None
                )
                if not isinstance(native, NativeComposition) or resource is None or slot not in native.placements:
                    message = "built extension lacks a valid composition placement or resource"
                    raise DrawInvariantError(message)
                if native.measure(node, resource.value, context) != native.contract.cost:
                    message = "built extension disagrees with independent measurement"
                    raise DrawInvariantError(message)
                components += native.contract.cost.get(Axis.COMPONENTS) - 1
                texts.extend(native.text)
                assets.update(use.value.key for use in native.resources)
            case scene.Row(items=items):
                if len(items) > limits.components.row_buttons:
                    msg = "built V2 action row exceeds its limit"
                    raise DrawInvariantError(msg)
                for item in items:
                    visit(item, in_panel=in_panel, slot="row")
            case scene.Button() | scene.RoutedButton() | scene.Link():
                if (not node.label and node.emoji is None) or len(node.label or "") > limits.components.button_label:
                    msg = "built V2 button violates its label limit"
                    raise DrawInvariantError(msg)
                if (isinstance(node, scene.RoutedButton) and len(node.route_id) > limits.components.custom_id) or (
                    isinstance(node, scene.Link) and len(node.url) > limits.components.link_url
                ):
                    msg = "built V2 button violates its destination limit"
                    raise DrawInvariantError(msg)
            case scene.Select() | scene.RoutedSelect() | scene.EntitySelect():
                components += 1  # Selects occupy an implicit action row.
                if select_violations(node, limits.components, OccurrenceId(("root",))):
                    msg_0 = "built V2 select violates its limits"
                    raise DrawInvariantError(msg_0)
            case scene.Text(content=content):
                texts.append(content)
            case scene.Time():
                instant = datetime.fromisoformat(node.instant)
                texts.append((node.prefix or "") + f"<t:{int(instant.timestamp())}:{node.style}>")
            case scene.ZonedTime():
                zoned = ZonedDateTime(datetime.fromisoformat(node.instant), node.timezone)
                texts.append((node.prefix or "") + zoned.isoformat())
            case scene.Gallery(items=items):
                if len(items) > limits.gallery_items or any(
                    len(item.description or "") > limits.gallery_item_description for item in items
                ):
                    message = "built gallery exceeds its limits"
                    raise DrawInvariantError(message)
                for item in items:
                    if item.asset_name is not None:
                        matches = [
                            use.value.key
                            for use in expected.resources.uses.values()
                            if isinstance(use.value, Asset) and use.value.name == item.asset_name
                        ]
                        if not matches:
                            message = "built gallery has an undeclared asset"
                            raise DrawInvariantError(message)
                        assets.update(matches)
            case scene.File():
                assets.add(node.asset_key)
                use = expected.resources.uses.get(ResourceIdentity("attachment", node.asset_key))
                if (
                    use is None
                    or not isinstance(use.value, Asset)
                    or (node.name, node.media_type) != (use.value.name, use.value.media_type)
                ):
                    message = "built file disagrees with its declared shared asset"
                    raise DrawInvariantError(message)
            case scene.Section(texts=children, accessory=accessory):
                if not 1 <= len(children) <= limits.section_texts or not isinstance(
                    accessory,
                    scene.Thumbnail
                    | scene.Button
                    | scene.RoutedButton
                    | scene.Link
                    | scene.PremiumButton
                    | scene.Extension,
                ):
                    message = "built thumbnail section violates its structure"
                    raise DrawInvariantError(message)
                for child in children:
                    visit(child, in_panel=in_panel)
                visit(accessory, in_panel=in_panel, slot="accessory")
            case scene.Thumbnail():
                if len(node.description or "") > limits.gallery_item_description:
                    message = "built thumbnail description exceeds its limit"
                    raise DrawInvariantError(message)
            case scene.PremiumButton():
                if node.sku_id <= 0 or DiscordCapability.ACTIONS_PREMIUM not in context.capabilities:
                    message = "built premium button lacks a valid SKU or capability"
                    raise DrawInvariantError(message)
            case scene.Separator():
                pass
            case scene.Panel():
                if in_panel:
                    message = "built V2 container is nested inside another container"
                    raise DrawInvariantError(message)
                for child in node.children:
                    visit(child, in_panel=True, slot="panel")
            case _:  # pyright: ignore[reportUnnecessaryComparison]  # Validate external scenes.
                message = "unexpected node in shared V2 composition"
                raise DrawInvariantError(message)

    for node in body.children:
        visit(node, in_panel=False)
    actual = ResourceCost(
        {
            Axis.COMPONENTS: components,
            Axis.DISPLAY_TEXT: sum(map(len, texts)),
            Axis.ATTACHMENTS: sum(
                isinstance(use.value, Asset) and use.value.url is None
                for identity, use in expected.resources.uses.items()
                if identity.kind == "attachment" and identity.key in assets
            ),
        }
    )
    if (
        actual != expected.cost
        or tuple(texts) != expected.text
        or body != expected.preparation
        or not actual.within(limits.capacities)
    ):
        message = "built V2 composition disagrees with evaluation"
        raise DrawInvariantError(message)
