"""Plan documents and render complete Discord message payloads.

The planner chooses a scene that fits the target; the renderer constructs its native
discord.py view and attachments. RenderedMessage keeps the payload beside its plan,
whose bindings and proposed presentation-state updates a live frontend needs after
delivery. These helpers construct messages without sending them or mounting components.
"""

from typing import TYPE_CHECKING, Any, Unpack

import discord
from squid_ui.authoring.semantic import DocumentLike, LayoutNode
from squid_ui.chrome import Chrome
from squid_ui.chrome import default as default_chrome
from squid_ui.content.text import NEUTRAL, Localization
from squid_ui.ext.discord import scene
from squid_ui.ext.discord.adapter import require_discord_py_target
from squid_ui.ext.discord.capabilities import DiscordAdapterCapability
from squid_ui.ext.discord.limits import V2Limits
from squid_ui.ext.discord.messages.payload import MessageModeError, MessagePayload
from squid_ui.ext.discord.rendering.pipeline import RenderedMessage, plan_and_draw
from squid_ui.ext.discord.rendering.v2 import V2Renderer, Wire
from squid_ui.ext.discord.target import DISCORD_V2_DPY27
from squid_ui.ext.discord.target_types import ComponentsV2Target, DiscordPy27Adapter, DiscordPyAdapter
from squid_ui.palette import DEFAULT_PALETTE, Palette
from squid_ui.planning.caches import ExactPlanCache, PartitionHintCache
from squid_ui.planning.request import PlanOptions, PlanRequest, StaticPlanOptions
from squid_ui.planning.resources import EMPTY_COST, ResourceCost
from squid_ui.planning.target import Target
from squid_ui.profiling import NOOP_OPERATION, OperationRecorder
from squid_ui.runtime.definition import Component
from squid_ui.runtime.expansion import render_static_document

if TYPE_CHECKING:
    from squid_ui.ext.discord.request import Request


def render_message[ProfileT: DiscordPyAdapter = DiscordPy27Adapter](
    rendered: DocumentLike[ComponentsV2Target, Request[Any, Any]],
    *,
    wire: Wire | None = None,
    renderer: V2Renderer | None = None,
    target: Target[V2Limits, scene.ComponentsV2, ComponentsV2Target, ProfileT] = DISCORD_V2_DPY27,
    cache: PartitionHintCache | None = None,
    snapshot: ExactPlanCache[scene.ComponentsV2] | None = None,
    profile: OperationRecorder = NOOP_OPERATION,
    **options: Unpack[PlanOptions],
) -> RenderedMessage[discord.ui.LayoutView, scene.ComponentsV2]:
    """Plan a logical document, then draw its resolved Components V2 scene."""
    adapter = require_discord_py_target(target, DiscordAdapterCapability.RENDER_V2, "render a Components V2 message")
    payload, result = plan_and_draw(
        rendered,
        PlanRequest(target=target, **options),
        drawer=renderer if renderer is not None else V2Renderer(limits=target.limits, adapter=adapter),
        wire=wire,
        cache=cache,
        snapshot=snapshot,
        profile=profile,
    )
    return RenderedMessage(payload, result)


def render_static[ProfileT: DiscordPyAdapter = DiscordPy27Adapter](
    nodes: DocumentLike[ComponentsV2Target, Request[Any, Any]] | Component[ComponentsV2Target, Request[Any, Any]],
    *,
    target: Target[V2Limits, scene.ComponentsV2, ComponentsV2Target, ProfileT] = DISCORD_V2_DPY27,
    **options: Unpack[StaticPlanOptions],
) -> MessagePayload:
    """Render a sessionless Components V2 payload without mounting or sending it.

    A Component is rendered once, without starting its reactive lifecycle. Use routed
    controls for interactions; local callbacks require a mounted frontend.
    """
    document = render_static_document(nodes, options.get("localization", NEUTRAL))
    return render_message(document, target=target, **options).payload


def render_item[ProfileT: DiscordPyAdapter = DiscordPy27Adapter](
    node: LayoutNode[ComponentsV2Target, Request[Any, Any]],
    *,
    target: Target[V2Limits, scene.ComponentsV2, ComponentsV2Target, ProfileT] = DISCORD_V2_DPY27,
    chrome: Chrome = default_chrome,
    localization: Localization = NEUTRAL,
    palette: Palette = DEFAULT_PALETTE,
    reservation: ResourceCost = EMPTY_COST,
) -> discord.ui.Item[Any]:
    """Render one node to a detached item, for composition into a host-assembled view.

    Prefer `contribute`, which measures the host view and places the region atomically.
    This is for a caller assembling the surrounding view itself and knowing its own budget,
    which is what `reservation` states.

    Detaching the item from the view the renderer built is legal only here: the renderer owns
    that object, and it is discarded on the way out, so nothing half-built survives the call.

    Raises:
        MessageModeError: The node did not render to exactly one item.
    """
    payload = render_static(
        [node], target=target, chrome=chrome, localization=localization, palette=palette, reservation=reservation
    )
    layout = payload.layout
    children = layout.children
    if len(children) != 1:
        message = (
            "render_item() requires a node that resolves to exactly one Discord item; "
            "use contribute() for a multi-item region"
        )
        raise MessageModeError(message)
    item = children[0]
    layout.remove_item(item)
    return item
