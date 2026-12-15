"""Render classic Discord messages and contribute regions to host-owned payloads.

Classic messages split their display across content, embeds, and an optional control
view; MessagePayload keeps those parts together for delivery. Use this module's
render_message or render_static to choose that mode explicitly. The package-level
rendering helpers produce Components V2, whose layout view owns the whole display.
"""

import logging
from collections.abc import Mapping, Sequence
from copy import copy
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Any, Literal, Unpack, cast

import discord
from squid_ui.authoring.semantic import DocumentLike
from squid_ui.chrome import Chrome
from squid_ui.chrome import default as default_chrome
from squid_ui.content.assets import Asset
from squid_ui.content.temporal import ZonedDateTime
from squid_ui.content.text import NEUTRAL, Localization, TextLike
from squid_ui.content.text import Text as TextExpression
from squid_ui.errors import ExistingLayoutError
from squid_ui.ext.discord import scene
from squid_ui.ext.discord._factories import (
    button,
    check_content,
    code,
    controls,
    entity_select,
    footer,
    heading,
    lines,
    link_button,
    option,
    premium_button,
    routed_button,
    routed_select,
    row,
    select,
    text,
)
from squid_ui.ext.discord.adapter import require_discord_py_target
from squid_ui.ext.discord.capabilities import DiscordAdapterCapability
from squid_ui.ext.discord.fragments import _reject_dispatchable
from squid_ui.ext.discord.inspection import (
    audit_classic_payload,
    effective_rows,
    measure,
    measure_classic,
)
from squid_ui.ext.discord.limits import CLASSIC_LIMITS, Axis, ClassicLimits
from squid_ui.ext.discord.messages.attachments import files_for
from squid_ui.ext.discord.messages.payload import MessageMode, MessageModeError, MessagePayload
from squid_ui.ext.discord.primitives.nodes import (
    Card,
    CardAuthor,
    CardField,
    CardFooter,
    CardMedia,
    CardText,
    Content,
    Node,
    Text,
)
from squid_ui.ext.discord.rendering.classic import ClassicRenderer, Wire
from squid_ui.ext.discord.rendering.pipeline import RenderedMessage, plan_and_draw
from squid_ui.ext.discord.target import DISCORD_V1_DPY27
from squid_ui.ext.discord.target_types import ClassicTarget, DiscordPy27Adapter, DiscordPyAdapter
from squid_ui.pages import PagePosition
from squid_ui.palette import DEFAULT_PALETTE, Color, Palette
from squid_ui.planning.caches import ExactPlanCache, PartitionHintCache
from squid_ui.planning.request import PlanOptions, PlanRequest, StaticPlanOptions
from squid_ui.planning.resources import EMPTY_COST, ResourceCost
from squid_ui.planning.result import PlanReport, PlanResult
from squid_ui.planning.target import Target
from squid_ui.profiling import NOOP_OPERATION, OperationRecorder
from squid_ui.runtime.definition import Component
from squid_ui.runtime.expansion import render_static_document
from squid_ui.target_types import Renderable

if TYPE_CHECKING:
    from squid_ui.ext.discord.request import Request

logger = logging.getLogger(__name__)

type Child = Renderable[ClassicTarget] | TextLike | Literal[False] | None


def content(value: TextLike, *, priority: int = 0) -> Content:
    """Build the exact classic message content field."""
    value = TextExpression(value)
    return Content(value, priority=priority)


def card_field(name: CardText, value: CardText, *, inline: bool = False) -> CardField:
    """Build one exact classic card field."""
    name = name if isinstance(name, Text) else TextExpression(name)
    value = value if isinstance(value, Text) else TextExpression(value)
    return CardField(name, value, inline)


def card_author(name: CardText, *, url: str | None = None, icon_url: str | None = None) -> CardAuthor:
    """Build exact classic card author metadata."""
    name = name if isinstance(name, Text) else TextExpression(name)
    return CardAuthor(name, url, icon_url)


def card_footer(value: CardText, *, icon_url: str | None = None) -> CardFooter:
    """Build exact classic card footer metadata."""
    value = value if isinstance(value, Text) else TextExpression(value)
    return CardFooter(value, icon_url)


def card_media(url: str, *, description: TextLike | None = None) -> CardMedia:
    """Build exact classic card image or thumbnail metadata."""
    description = None if description is None else TextExpression(description)
    return CardMedia(url, description)


def card(
    *children: Child,
    title: CardText | None = None,
    url: str | None = None,
    fields: tuple[CardField, ...] = (),
    footer: CardFooter | None = None,
    author: CardAuthor | None = None,
    accent: Color | None = None,
    image: CardMedia | None = None,
    thumbnail: CardMedia | None = None,
    timestamp: ZonedDateTime | datetime | None = None,
) -> Card:
    """Build an exact classic embed with normalized description children."""
    title = title if title is None or isinstance(title, Text) else TextExpression(title)
    normalized: list[Node] = []
    for index, child in enumerate(children):
        if child is None or child is False:
            continue
        check_content(child, index)
        if isinstance(child, Renderable):
            normalized.append(cast(Node, child))
        else:
            normalized.append(text(child))
    return Card(tuple(normalized), title, url, fields, footer, author, accent, image, thumbnail, timestamp)


def render_message[ProfileT: DiscordPyAdapter = DiscordPy27Adapter](
    rendered: DocumentLike[ClassicTarget, Request],
    *,
    wire: Wire | None = None,
    renderer: ClassicRenderer | None = None,
    target: Target[ClassicLimits, scene.ClassicMessage, ClassicTarget, ProfileT] = DISCORD_V1_DPY27,
    cache: PartitionHintCache | None = None,
    snapshot: ExactPlanCache[scene.ClassicMessage] | None = None,
    profile: OperationRecorder = NOOP_OPERATION,
    **options: Unpack[PlanOptions],
) -> RenderedMessage[discord.ui.View | None, scene.ClassicMessage]:
    """Plan a logical document, then draw the complete classic message it resolves to."""
    adapter = require_discord_py_target(target, DiscordAdapterCapability.RENDER_CLASSIC, "render a classic message")
    payload, result = plan_and_draw(
        rendered,
        PlanRequest(target=target, **options),
        drawer=renderer if renderer is not None else ClassicRenderer(limits=target.limits, adapter=adapter),
        wire=wire,
        cache=cache,
        snapshot=snapshot,
        profile=profile,
    )
    return RenderedMessage(payload, result)


def render_static[ProfileT: DiscordPyAdapter = DiscordPy27Adapter](
    nodes: DocumentLike[ClassicTarget, Request] | Component[ClassicTarget, Request],
    *,
    target: Target[ClassicLimits, scene.ClassicMessage, ClassicTarget, ProfileT] = DISCORD_V1_DPY27,
    **options: Unpack[StaticPlanOptions],
) -> MessagePayload:
    """Render a sessionless classic payload without mounting or sending it.

    A Component is rendered once, without starting its reactive lifecycle. Use routed
    controls for interactions; local callbacks require a mounted frontend.
    """
    document = render_static_document(nodes, options.get("localization", NEUTRAL))
    return render_message(document, target=target, **options).payload


@dataclass(slots=True)
class AttachedClassicContribution:
    """A merged classic payload and the controls inserted into its host view.

    The host view is mutated; content, embed references, and assets are collected into
    a new payload. remove only removes inserted controls, so the host must rebuild the
    payload to remove contributed content, embeds, or files.
    """

    payload: MessagePayload
    plan: PlanResult[scene.ClassicMessage]
    view: discord.ui.View | None
    items: tuple[discord.ui.Item[Any], ...]
    """Exactly the items inserted, by identity, so `remove` cannot take a lookalike."""
    assets: tuple[Asset, ...]
    fingerprint: str

    @property
    def report(self) -> PlanReport:
        """The plan's degradation report, so a one-call contribution never hides one."""
        return self.plan.report

    def build_files(self) -> list[discord.File]:
        """Materialize fresh file wrappers for this contribution."""
        return files_for(self.assets)

    def stale(self) -> bool:
        """Compare the merged payload's current measurements with its attachment-time fingerprint."""
        return measure(self.payload).fingerprint != self.fingerprint

    def remove(self) -> None:
        """Remove exactly the items this contribution inserted.

        Identity-based, so a host replacement carrying the same custom id is never mistaken
        for the item it replaced.
        """
        if self.view is None:
            return
        for item in self.items:
            if any(child is item for child in self.view.children):
                self.view.remove_item(item)


def contribute(
    document: DocumentLike[ClassicTarget, Request],
    *,
    to: MessagePayload,
    followed_by: Sequence[discord.Embed] = (),
    followed_by_controls: Sequence[discord.ui.Item[Any]] = (),
    reserve: ResourceCost = EMPTY_COST,
    attachments: int = 0,
    target: Target = DISCORD_V1_DPY27,
    chrome: Chrome = default_chrome,
    localization: Localization = NEUTRAL,
    palette: Palette = DEFAULT_PALETTE,
    strict: bool = False,
    positions: Mapping[str, PagePosition] | None = None,
) -> AttachedClassicContribution:
    """Plan a region into what a host-owned classic message leaves unspent, and place it.

    Squid replaces whole embeds and whole control regions, never anything finer. Splicing
    fields into a host-authored embed would mean owning that embed's internal layout and
    overflow policy without owning the embed, so it is not offered.

    Squid controls stay limited to links and routed actions. The host can append its own
    unattached items via followed_by_controls. Their rows are local to that group and
    follow the Squid controls. A host without a view gets one if needed.

    This never sends: delivery stays with the owner of the message. Note that routed controls
    do not run the host view's checks and do not refresh its timeout.
    """
    if to.mode is not MessageMode.CLASSIC:
        message = f"Expected a classic host payload, got {to.mode.value}"
        raise MessageModeError(message)
    limits = target.limits
    trailing_embeds = tuple(followed_by)
    trailing_controls = tuple(followed_by_controls)

    host = measure_classic(to, attachments=attachments, limits=limits)
    host.raise_if_invalid()

    trailing_cost, trailing_rows = _measure_trailing(trailing_embeds, trailing_controls, limits)
    reservation = host.reserved + reserve + trailing_cost
    excess = [f"{used} {axis} exceed {cap}" for axis, used, cap in reservation.over(limits.capacities)]
    if excess:
        raise ExistingLayoutError(excess)

    rendered = render_message(
        document,
        target=target,
        chrome=chrome,
        localization=localization,
        palette=palette,
        strict=strict,
        reservation=reservation,
        positions=positions,
    )
    staged = rendered.payload
    staging = staged.view if isinstance(staged.view, discord.ui.View) else None
    if staging is not None:
        _reject_dispatchable(staging)

    host_view = to.view if isinstance(to.view, discord.ui.View) else None
    if host_view is None and trailing_controls:
        host_view = discord.ui.View(timeout=None)
    staged_items = tuple(staging.children) if staging is not None else ()
    staged_rows = effective_rows(staging) if staging is not None else ()
    offset = host.reserved.get(Axis.ROWS)
    after = offset + max(staged_rows, default=-1) + 1
    placements = tuple(offset + row for row in staged_rows) + tuple(after + row for row in trailing_rows)
    additions = (*staged_items, *trailing_controls)
    merged = MessagePayload.classic(
        content=to.content if to.content is not None else staged.content,
        embeds=(*to.embeds, *staged.embeds, *trailing_embeds),
        view=host_view if host_view is not None else staging,
        assets=(*to.assets, *staged.assets),
    )

    problems = audit_classic_payload(
        content=merged.content,
        embeds=merged.embeds,
        view=None,
        attachments=attachments + len(merged.assets),
        limits=limits,
    )
    total = host.usage.get(Axis.CONTROLS) + len(additions)
    if total > limits.controls:
        problems.append(f"{total} view children exceed {limits.controls}")
    rows = max(placements, default=-1) + 1
    if rows > limits.rows:
        problems.append(f"{rows} action rows exceed {limits.rows}")

    seen = {site.custom_id for site in host.custom_ids}
    for item in additions:
        custom_id = getattr(item, "custom_id", None)
        if isinstance(custom_id, str):
            if custom_id in seen:
                problems.append(f"custom id {custom_id!r} is already used in this message")
            seen.add(custom_id)
    if problems:
        # Nothing has moved yet. Preflight is complete before mutation precisely so a
        # rejected contribution leaves the host exactly as it was found.
        raise ExistingLayoutError(problems)

    if host_view is not None and additions:
        _insert(host_view, staging, additions, placements)
    return AttachedClassicContribution(
        payload=merged,
        plan=rendered.plan,
        view=merged.view if isinstance(merged.view, discord.ui.View) else None,
        items=additions,
        assets=merged.assets,
        fingerprint=measure(merged).fingerprint,
    )


def _measure_trailing(
    embeds: Sequence[discord.Embed], controls: Sequence[discord.ui.Item[Any]], limits: ClassicLimits
) -> tuple[ResourceCost, tuple[int, ...]]:
    """Let discord.py pack a copy of the group without taking ownership of the items."""
    if not embeds and not controls:
        return EMPTY_COST, ()
    preview = None
    if controls:
        if len({id(item) for item in controls}) != len(controls):
            raise ExistingLayoutError(["the same trailing control was supplied more than once"])
        preview = discord.ui.View(timeout=None)
        for item in controls:
            if item.view is not None or item.parent is not None:
                raise ExistingLayoutError(
                    [f"trailing item {type(item).__name__} already belongs to another view or row"]
                )
            try:
                preview.add_item(copy(item))
            except (TypeError, ValueError) as error:
                raise ExistingLayoutError([str(error)]) from error
    measured = measure_classic(MessagePayload.classic(view=preview, embeds=embeds), limits=limits)
    measured.raise_if_invalid()
    # Empty rows in a separate group do not serialize, so only reserve occupied ones.
    assigned = effective_rows(preview) if preview is not None else ()
    ordinal = {row: i for i, row in enumerate(sorted(set(assigned)))}
    return measured.usage, tuple(ordinal[row] for row in assigned)


def _insert(
    host: discord.ui.View,
    staging: discord.ui.View | None,
    items: Sequence[discord.ui.Item[Any]],
    placements: Sequence[int],
) -> None:
    """Move staged and trailing controls into the host, rolling back on failure."""
    try:
        for item, row in zip(items, placements, strict=True):
            if staging is not None and item.view is staging:
                staging.remove_item(item)
                item.row = row
                host.add_item(item)
                continue
            # The SDK keeps the assigned row separately. Preserve the host's
            # requested row so its item can be reused after removal.
            requested = item.row
            item.row = row
            try:
                host.add_item(item)
            finally:
                item.row = requested
    except Exception:
        for item in reversed(items):
            if item.view is host:
                host.remove_item(item)
        raise


__all__ = [
    "CLASSIC_LIMITS",
    "AttachedClassicContribution",
    "ClassicRenderer",
    "button",
    "card",
    "card_author",
    "card_field",
    "card_footer",
    "card_media",
    "code",
    "content",
    "contribute",
    "controls",
    "entity_select",
    "footer",
    "heading",
    "lines",
    "link_button",
    "option",
    "premium_button",
    "render_message",
    "render_static",
    "routed_button",
    "routed_select",
    "row",
    "select",
    "text",
]
