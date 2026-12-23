"""Turn planned Components V2 scenes into discord.py message payloads.

Planning has already chosen the layout and fitted its content. This renderer compiles
the scene into drawing steps, executes them to build a fresh view, and audits the native
result. Local action controls ask the MessageRoot's wire callback to attach dispatch;
routed controls carry their route ID and are dispatched separately by a Router.
"""

from collections.abc import Callable, Hashable
from dataclasses import dataclass
from typing import Any, cast

import discord
from squid_ui.content.text import discord_text
from squid_ui.errors import DrawInvariantError
from squid_ui.ext.discord import scene
from squid_ui.ext.discord import scene as discord_scene
from squid_ui.ext.discord.adapter import DISCORD_PY_27_ADAPTER, require_discord_py_capability
from squid_ui.ext.discord.capabilities import DiscordAdapterCapability
from squid_ui.ext.discord.conformance import LimitViolationError, conform
from squid_ui.ext.discord.limits import LIMITS, V2Limits
from squid_ui.ext.discord.messages.attachments import attachment_assets
from squid_ui.ext.discord.messages.payload import MessagePayload
from squid_ui.ext.discord.native_items import (
    ActionRow,
    Collapsible,
    CollapsibleItem,
    OverflowGroup,
    OverflowItem,
    OverflowMenu,
    Section,
    SizedThumbnail,
)
from squid_ui.ext.discord.rendering.cache import RenderProgramCache
from squid_ui.ext.discord.rendering.controls import Control as Control
from squid_ui.ext.discord.rendering.controls import RoutedItem as RoutedItem
from squid_ui.ext.discord.rendering.controls import RoutedSelectItem as RoutedSelectItem
from squid_ui.ext.discord.rendering.controls import Wire as Wire
from squid_ui.ext.discord.rendering.controls import draw_control
from squid_ui.ext.discord.target import DISCORD_V2_DPY27
from squid_ui.ext.discord.target_types import DiscordPyAdapter
from squid_ui.planning.resources import ResourceIdentity
from squid_ui.planning.result import PlanResult
from squid_ui.planning.target import AdapterProfileView

type Accessory = scene.Thumbnail | scene.RowItem
"""What may sit beside a section or inside a row -- `scene.Section.accessory`'s own type."""
type ViewFactory = Callable[[], discord.ui.LayoutView]


@dataclass(frozen=True, slots=True)
class _V2Text:
    text: str


@dataclass(frozen=True, slots=True)
class _V2Panel:
    node: scene.Panel
    children: tuple[_V2Instruction, ...]


@dataclass(frozen=True, slots=True)
class _V2Section:
    texts: tuple[str, ...]
    accessory: Accessory


@dataclass(frozen=True, slots=True)
class _V2Collapsible:
    items: tuple[tuple[scene.CollapsibleItem, tuple[_V2Instruction, ...]], ...]


type _V2Instruction = (
    _V2Text
    | _V2Panel
    | _V2Collapsible
    | _V2Section
    | scene.File
    | scene.Separator
    | scene.Row
    | scene.Gallery
    | scene.Thumbnail
    | scene.OverflowMenu
    | scene.Control
)
"""Text and nested layouts are compiled once. Leaf controls and media already carry their drawing inputs."""


@dataclass(frozen=True, slots=True)
class _V2Program:
    children: tuple[_V2Instruction, ...]
    opaque: bool = False

    @classmethod
    def from_scene(cls, document: scene.Scene[scene.ComponentsV2]) -> _V2Program:
        children = tuple(_compile_item(child) for child in document.expect_body(discord_scene.ComponentsV2).children)
        return cls(children, any(map(_opaque, children)))


class StaticView(discord.ui.LayoutView):
    """A rendered view with no interaction session or timeout."""

    def __init__(self) -> None:
        super().__init__(timeout=None)


def _compile_item(node: scene.Node) -> _V2Instruction:
    match node:
        case scene.Text() as text:
            return _V2Text(discord_text(text))
        case scene.Time() | scene.ZonedTime():
            return _V2Text((node.prefix or "") + node.display)
        case scene.Panel(children=children):
            return _V2Panel(node, tuple(map(_compile_item, children)))
        case scene.Collapsible(items=items):
            return _V2Collapsible(tuple((item, tuple(map(_compile_item, item.children))) for item in items))
        case scene.Section(texts=texts, accessory=accessory):
            return _V2Section(
                tuple(discord_text(text) for text in texts),
                accessory,
            )
        case (
            scene.File()
            | scene.Separator()
            | scene.Row()
            | scene.Select()
            | scene.EntitySelect()
            | scene.RoutedSelect()
            | scene.Gallery()
            | scene.Thumbnail()
            | scene.Link()
            | scene.PremiumButton()
            | scene.Button()
            | scene.RoutedButton()
            | scene.OverflowMenu()
            | scene.Extension()
        ):
            return node
    message = f"unsupported Components V2 scene node {type(node).__name__}"
    raise DrawInvariantError(message)


def _opaque(instruction: _V2Instruction) -> bool:
    """Return whether a native extension prevents reuse of the program's audit result."""
    match instruction:
        case scene.Extension():
            return True
        case _V2Panel(children=children):
            return any(map(_opaque, children))
        case _V2Collapsible(items=items):
            return any(_opaque(child) for _, children in items for child in children)
        case scene.Row(items=items):
            return any(map(_opaque, items))
        case _V2Section(accessory=accessory):
            return _opaque(accessory)
        case _:
            return False


class V2Renderer:
    """Draw a resolved Components V2 scene without making layout decisions.

    Static draws reuse drawing programs and create fresh views and controls.
    Mounted draws compile directly and bind controls through the supplied wire.
    The optional matching plan supplies bindings, extensions, and attachments.
    """

    def __init__(
        self,
        *,
        limits: V2Limits = LIMITS,
        audit: bool = True,
        view_factory: ViewFactory = StaticView,
        adapter: AdapterProfileView[DiscordPyAdapter] = DISCORD_PY_27_ADAPTER,
        cache: RenderProgramCache | None = None,
    ) -> None:
        require_discord_py_capability(adapter, DiscordAdapterCapability.RENDER_V2, "render Components V2")
        self.limits = limits
        self.audit = audit
        self.view_factory = view_factory
        self.cache = cache

    def draw(
        self,
        document: scene.Scene[scene.ComponentsV2],
        *,
        plan: PlanResult[scene.ComponentsV2] | None = None,
        wire: Wire | None = None,
    ) -> MessagePayload:
        """Draw a view and include upload assets from the matching plan, when supplied."""
        return MessagePayload.components_v2(
            self.view(document, plan=plan, wire=wire),
            assets=attachment_assets(plan),
        )

    def view(
        self,
        document: scene.Scene[scene.ComponentsV2],
        *,
        plan: PlanResult[scene.ComponentsV2] | None = None,
        wire: Wire | None = None,
    ) -> discord.ui.LayoutView:
        """Build a fresh view, checking the scene protocol and target first.

        With audit enabled, inspect the result unless an unchanged static program already
        passed. Custom factories, mounted wiring, and native extensions are audited on
        every draw because their SDK objects can differ between calls.
        """
        if document.protocol != scene.Codec.protocol:
            message = f"V2Renderer cannot draw scene protocol {document.protocol}"
            raise DrawInvariantError(message)
        if document.target != DISCORD_V2_DPY27.id:
            message = f"V2Renderer cannot draw target {document.target!r}"
            raise DrawInvariantError(message)
        if document.target_version != 1:
            message = f"V2Renderer cannot draw Discord target version {document.target_version}"
            raise DrawInvariantError(message)
        key = None
        if wire is None:
            if self.cache is None:
                self.cache = RenderProgramCache()
            key = self._cache_key(document, plan)
            program, certified = self.cache.resolve(key, _V2Program, lambda: _V2Program.from_scene(document))
        else:
            program, certified = _V2Program.from_scene(document), False
        view = self.view_factory()
        for child in program.children:
            view.add_item(self._execute(child, plan=plan, wire=wire))

        certifiable = self.view_factory is StaticView and wire is None and not program.opaque
        if self.audit and (not certified or not certifiable):
            try:
                conform(view, strict=True, limits=self.limits)
            except LimitViolationError as error:
                message = "Discord drawing violated its planned limits: " + "; ".join(error.interventions)
                raise DrawInvariantError(message) from error
        if self.cache is not None and key is not None:
            self.cache.put(key, program, certified=certified or (self.audit and certifiable))
        return view

    def _cache_key(
        self,
        document: scene.Scene[scene.ComponentsV2],
        plan: PlanResult[scene.ComponentsV2] | None,
    ) -> Hashable:
        fingerprint = plan.report.scene_fingerprint if plan is not None else scene.Codec.fingerprint(document)
        factory = "static" if self.view_factory is StaticView else "custom"
        return "discord.components-v2", fingerprint, self.limits, factory

    @staticmethod
    def _extension(
        node: scene.Extension,
        plan: PlanResult[scene.ComponentsV2] | None,
    ) -> discord.ui.Item[Any]:
        if plan is None:
            message = f"unsupported Discord scene extension {node.kind!r}"
            raise DrawInvariantError(message)
        key = node.payload.get("resource")
        item = plan.resources.get(ResourceIdentity("native", key)) if isinstance(key, str) else None
        if not isinstance(item, discord.ui.Item):
            message = f"Discord extension resource {key!r} is not an Item"
            raise DrawInvariantError(message)
        return item

    def _execute(
        self,
        instruction: _V2Instruction,
        *,
        plan: PlanResult[scene.ComponentsV2] | None,
        wire: Wire | None,
    ) -> discord.ui.Item[Any]:
        match instruction:
            case _V2Text(text=text):
                return discord.ui.TextDisplay(text)
            case scene.File():
                return discord.ui.File(f"attachment://{instruction.name}", spoiler=instruction.spoiler)
            case _V2Panel():
                return self._draw_panel(instruction, plan=plan, wire=wire)
            case _V2Collapsible(items=items):
                return Collapsible(
                    [
                        CollapsibleItem(
                            item.label,
                            tuple(self._execute(child, plan=plan, wire=wire) for child in children),
                            item.description,
                            item.expanded,
                        )
                        for item, children in items
                    ]
                )
            case _V2Section():
                return self._draw_section(instruction, plan=plan, wire=wire)
            case scene.Separator():
                return self._draw_separator(instruction)
            case scene.Row(items=items):
                return ActionRow(*(self._execute(child, plan=plan, wire=wire) for child in items))
            case scene.Select() | scene.EntitySelect() | scene.RoutedSelect():
                return discord.ui.ActionRow(draw_control(instruction, plan=plan, wire=wire))
            case scene.Gallery():
                return self._draw_gallery(instruction)
            case scene.Thumbnail():
                return SizedThumbnail(
                    instruction.url,
                    description=instruction.description,
                    spoiler=instruction.spoiler,
                    size=instruction.size,
                )
            case scene.Link() | scene.PremiumButton() | scene.Button() | scene.RoutedButton():
                return draw_control(instruction, plan=plan, wire=wire)
            case scene.OverflowMenu(groups=groups):
                return OverflowMenu(
                    [
                        OverflowGroup(
                            tuple(
                                OverflowItem(
                                    cast(discord.ui.Button[Any], draw_control(item.control, plan=plan, wire=wire)),
                                    item.description,
                                )
                                for item in group.items
                            ),
                            group.label,
                        )
                        for group in groups
                    ]
                )
            case scene.Extension():
                return self._extension(instruction, plan)

    def _draw_panel(
        self, instruction: _V2Panel, plan: PlanResult[scene.ComponentsV2] | None, wire: Wire | None
    ) -> discord.ui.Item[Any]:
        return discord.ui.Container(
            *(self._execute(child, plan=plan, wire=wire) for child in instruction.children),
            accent_colour=instruction.node.accent,
            spoiler=instruction.node.spoiler,
        )

    def _draw_section(
        self, instruction: _V2Section, plan: PlanResult[scene.ComponentsV2] | None, wire: Wire | None
    ) -> discord.ui.Item[Any]:
        return Section(
            *(discord.ui.TextDisplay(text) for text in instruction.texts),
            accessory=self._execute(instruction.accessory, plan=plan, wire=wire),
        )

    def _draw_separator(self, node: scene.Separator) -> discord.ui.Item[Any]:
        spacing = discord.SeparatorSpacing.large if node.large else discord.SeparatorSpacing.small
        return discord.ui.Separator(visible=node.visible, spacing=spacing)

    def _draw_gallery(self, node: scene.Gallery) -> discord.ui.Item[Any]:
        return discord.ui.MediaGallery(
            *(
                discord.MediaGalleryItem(
                    f"attachment://{entry.asset_name}" if entry.asset_name is not None else entry.url,
                    description=entry.description,
                    spoiler=entry.spoiler,
                )
                for entry in node.items
            )
        )
