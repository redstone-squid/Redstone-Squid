"""HTML preview drawing for Discord Components V2 scenes."""

import json

import htpy as h
from markupsafe import Markup as SafeHtml

from squid_ui.content.assets import http_url
from squid_ui.content.text import Markup
from squid_ui.errors import DrawInvariantError
from squid_ui.ext.discord import _preview_controls as controls
from squid_ui.ext.discord import scene
from squid_ui.ext.discord._preview_markdown import DISCORD_MARKDOWN
from squid_ui.ext.discord._preview_styles import PREVIEW_CSS as PREVIEW_CSS
from squid_ui.ext.discord.media import ThumbnailSize
from squid_ui.ext.html.assets import AssetUrls
from squid_ui.ext.html.markup import markdown
from squid_ui.planning.result import PlanResult
from squid_ui.planning.target import AssetResolver


class DiscordPreviewRenderer:
    """Draw a Components V2 tree as HTML for inspection, without interaction dispatch.

    CSS is trusted host configuration. The preview resolves file links and images
    using the same HTTP(S) URL policy and inline asset handling as semantic HTML.
    """

    def __init__(
        self,
        *,
        standalone: bool = False,
        css: str = PREVIEW_CSS,
        asset_resolver: AssetResolver | None = None,
    ) -> None:
        self.standalone = standalone
        self.css = css
        self.asset_resolver = asset_resolver

    def draw(
        self,
        document: scene.Scene[scene.ComponentsV2],
        *,
        plan: PlanResult[scene.ComponentsV2] | None = None,
    ) -> str:
        if document.protocol != scene.Codec.protocol:
            message = f"DiscordPreviewRenderer cannot draw scene protocol {document.protocol}"
            raise DrawInvariantError(message)
        if document.target_version != 1:
            message = f"DiscordPreviewRenderer cannot preview target version {document.target_version}"
            raise DrawInvariantError(message)
        if not isinstance(document.body, scene.ComponentsV2):
            # Check the body shape: classic messages have content and embeds, not this tree.
            message = f"HTML preview cannot draw a {type(document.body).__name__} body"
            raise DrawInvariantError(message)
        pager_data = json.dumps(
            [pager.browser_state() for pager in document.pagers],
            separators=(",", ":"),
        )
        assets = AssetUrls(document.assets, plan, self.asset_resolver)

        root = h.div(
            class_="squid-view",
            data_squid_protocol=document.protocol,
            data_squid_target=document.target,
            data_squid_pagers=pager_data,
        )[tuple(self._node(child, assets) for child in document.body.children)]
        if not self.standalone:
            return str(root.__html__())
        head = h.head[
            h.meta(charset="utf-8"),
            h.meta(name="viewport", content="width=device-width,initial-scale=1"),
            h.title["Discord preview"],
            h.style[SafeHtml(self.css)],
        ]
        return str(h.html(lang="und")[head, h.body[root]].__html__())

    def _node(
        self,
        node: scene.Node,
        assets: AssetUrls,
    ) -> h.Node:
        match node:
            case scene.Text():
                return self._text(node)
            case scene.Time():
                return self._time(node)
            case scene.ZonedTime():
                return self._zoned_time(node)
            case scene.File():
                return self._file(node, assets)
            case scene.Separator():
                return self._separator(node)
            case scene.Panel():
                return self._panel(node, assets)
            case scene.Collapsible():
                return self._collapsible(node, assets)
            case scene.Section():
                return self._section(node, assets)
            case scene.Row():
                return self._row(node, assets)
            case scene.Button() | scene.RoutedButton() | scene.PremiumButton():
                return controls.button(node)
            case scene.Link():
                return controls.link(node)
            case scene.OverflowMenu():
                return controls.overflow_menu(node)
            case scene.Select() | scene.RoutedSelect() | scene.EntitySelect():
                return controls.select(node)
            case scene.Thumbnail():
                return self._thumbnail(node, assets)
            case scene.Gallery():
                return self._gallery(node, assets)
            case scene.Extension():
                return self._extension(node)
        message = f"DiscordPreviewRenderer cannot draw scene node {type(node).__name__}"
        raise DrawInvariantError(message)

    def _text(self, node: scene.Text) -> h.Element:
        content = (
            node.content
            if node.markup is Markup.PLAIN
            else SafeHtml(
                (DISCORD_MARKDOWN.render if node.markup is Markup.DISCORD_MARKDOWN else markdown)(
                    node.content, block=True
                )
            )
        )
        return h.div(class_="squid-text", data_squid_markup=node.markup.value)[content]

    def _time(self, node: scene.Time) -> h.Element:
        return h.div(class_="squid-text")[
            node.prefix or "",
            h.time(datetime=node.instant, data_squid_style=node.style)[node.instant],
        ]

    def _zoned_time(self, node: scene.ZonedTime) -> h.Element:
        return h.div(class_="squid-text")[
            node.prefix or "",
            h.time(datetime=node.instant, data_squid_timezone=node.timezone)[node.display],
        ]

    def _file(self, node: scene.File, assets: AssetUrls) -> h.Element:
        resolved = assets.by_key(node.asset_key, node.name, node.media_type)
        spoiler_class = " squid-spoiler" if node.spoiler else ""
        if resolved is None:
            return h.span(
                class_=f"squid-button squid-file{spoiler_class}",
                aria_disabled="true",
                tabindex=0 if node.spoiler else None,
            )[node.name]
        return h.a(
            class_=f"squid-button squid-link squid-file{spoiler_class}",
            href=resolved,
            download=node.name,
            tabindex=0 if node.spoiler else None,
        )[node.name]

    def _separator(self, node: scene.Separator) -> h.VoidElement:
        return h.hr(
            class_=["squid-separator", {"squid-separator--large": node.large}],
            aria_hidden=None if node.visible else "true",
        )

    def _panel(self, node: scene.Panel, assets: AssetUrls) -> h.Element:
        return h.section(
            class_=["squid-panel", {"squid-spoiler": node.spoiler}],
            tabindex=0 if node.spoiler else None,
            style=f"--squid-accent:#{node.accent:06x}" if node.accent is not None else None,
        )[tuple(self._node(child, assets) for child in node.children)]

    def _collapsible(self, node: scene.Collapsible, assets: AssetUrls) -> h.Element:
        return h.div(class_="squid-collapsible")[
            (
                h.details(open=item.expanded)[
                    h.summary[item.label, item.description and h.div(class_="squid-subtext")[item.description]],
                    (self._node(child, assets) for child in item.children),
                ]
                for item in node.items
            )
        ]

    def _section(self, node: scene.Section, assets: AssetUrls) -> h.Element:
        return h.section(class_="squid-section")[
            h.div[tuple(self._node(text, assets) for text in node.texts)],
            self._node(node.accessory, assets),
        ]

    def _row(self, node: scene.Row, assets: AssetUrls) -> h.Element:
        return h.div(class_="squid-row")[tuple(self._node(item, assets) for item in node.items)]

    def _thumbnail(self, node: scene.Thumbnail, assets: AssetUrls) -> h.VoidElement | None:
        safe = (
            assets.by_name(node.url.removeprefix("attachment://"))
            if node.url.startswith("attachment://")
            else http_url(node.url)
        )
        if safe is None:
            return None
        return h.img(
            class_=[
                "squid-thumbnail",
                {
                    "squid-spoiler": node.spoiler,
                    "squid-thumbnail--medium": node.size in (ThumbnailSize.MEDIUM, ThumbnailSize.MEDIUM_RESPONSIVE),
                    "squid-thumbnail--small": node.size is ThumbnailSize.SMALL,
                },
            ],
            src=safe,
            alt=node.description or "",
            tabindex=0 if node.spoiler else None,
        )

    def _gallery(self, node: scene.Gallery, assets: AssetUrls) -> h.Element:
        images: list[h.VoidElement] = []
        for item in node.items:
            url = assets.by_name(item.asset_name) if item.asset_name is not None else http_url(item.url)
            if url is not None:
                images.append(
                    h.img(
                        class_="squid-spoiler" if item.spoiler else "",
                        src=url,
                        alt=item.description or "",
                        tabindex=0 if item.spoiler else None,
                    )
                )
        return h.div(class_="squid-gallery")[images]

    def _extension(self, node: scene.Extension) -> h.Element:
        return h.div(
            class_="squid-extension", data_squid_extension=node.kind, data_squid_extension_version=node.version
        )
