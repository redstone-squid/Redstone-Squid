"""Safe mechanical drawing for semantic HTML scenes."""

import json
from collections.abc import Iterable
from html import escape

from squid_ui.content.assets import http_url
from squid_ui.content.text import Markup
from squid_ui.errors import DrawInvariantError
from squid_ui.ext.html import scene
from squid_ui.ext.html.assets import AssetUrls
from squid_ui.ext.html.markup import markdown
from squid_ui.ext.html.safety import attribute as _attribute
from squid_ui.planning.result import PlanResult
from squid_ui.planning.target import AssetResolver

DEFAULT_CSS = """
:root { color-scheme: light dark; font: 1rem/1.5 system-ui, sans-serif }
body { margin: 0; background: Canvas; color: CanvasText }
.squid-document {
  box-sizing: border-box;
  max-inline-size: 72rem;
  margin-inline: auto;
  padding: clamp(.75rem, 3vw, 2rem);
  overflow-wrap: anywhere;
}
.squid-document * { box-sizing: border-box; min-inline-size: 0 }
.squid-document, .squid-group, .squid-form fieldset, .squid-field,
.squid-section, .squid-article, .squid-block, .squid-aside {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 1rem;
}
p, h1, h2, h3, h4, h5, h6, figure, pre, ul, ol, dl, blockquote { margin: 0 }
hr { inline-size: 100%; margin: 0; border: 0; border-block-start: 1px solid GrayText }
.squid-action-row, .squid-cluster, .squid-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: .5rem;
}
.squid-actions > .squid-action-row, .squid-form { flex: 1 1 100% }
.squid-section, .squid-article, .squid-block, .squid-aside, [role=status] {
  padding: 1rem;
  border-inline-start: .25rem solid var(--squid-accent, GrayText);
  border-radius: .25rem;
  background: color-mix(in srgb, Canvas 92%, CanvasText);
}
.squid-gallery { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(10rem, 100%), 1fr)); gap: .75rem }
img { max-inline-size: 100%; block-size: auto; vertical-align: middle }
figure > img, details > img { display: block }
pre { overflow: auto }
.squid-bg-dark-blue { background: #002b36; color: white }
.squid-bg-orange { background: #cb4b16; color: white }
.squid-bg-marble-blue { background: #586e75; color: white }
.squid-bg-turquoise { background: #657b83; color: white }
.squid-bg-gray { background: #839496; color: black }
.squid-bg-indigo { background: #6c71c4; color: white }
.squid-bg-light-gray { background: #93a1a1; color: black }
.squid-bg-white { background: #fdf6e3; color: black }
.squid-text-gray { color: light-dark(#5c636a, #9aa1a9) }
.squid-text-red { color: light-dark(#b3261e, #ff8a80) }
.squid-text-green { color: light-dark(#2e6b12, #9ccc65) }
.squid-text-yellow { color: light-dark(#7a5900, #e6c04a) }
.squid-text-blue { color: light-dark(#1a5fa8, #7cb8f2) }
.squid-text-pink { color: light-dark(#a8246b, #f48fc0) }
.squid-text-cyan { color: light-dark(#0f6b66, #5fd0c7) }
.squid-text-white { color: light-dark(CanvasText, white) }
table { inline-size: 100%; border-collapse: collapse }
th, td { padding: .5rem; border: 1px solid color-mix(in srgb, CanvasText 25%, transparent); text-align: start }
.squid-form { max-inline-size: 36rem }
.squid-form fieldset { margin: 0; padding: 1rem; border: 1px solid GrayText; border-radius: .5rem }
.squid-form legend { font-weight: 650; font-size: 1.125rem; padding-inline: .375rem }
.squid-field { gap: .25rem }
.squid-field label { font-weight: 550 }
.squid-field:has(input[type=checkbox]) { grid-template-columns: auto 1fr; align-items: center }
.squid-field small { grid-column: 1 / -1 }
input, textarea, select, button { font: inherit; font-size: max(1rem, 1em) }
textarea, select, input:not([type=checkbox]) { inline-size: 100%; max-inline-size: 36rem; padding: .5rem }
textarea { min-block-size: 6rem; resize: vertical }
input[type=checkbox] { inline-size: 1.25rem; block-size: 1.25rem }
input[type=checkbox] + label, .squid-action-row > a, .squid-actions > a {
  display: flex;
  align-items: center;
  padding-inline: .5rem;
  min-block-size: 3rem;
}
button, textarea, select, input:not([type=checkbox]) {
  min-block-size: 3rem;
  border-radius: .375rem;
  border: 1px solid GrayText;
  background: Canvas;
  color: CanvasText;
}
button {
  padding: .5rem 1rem;
  min-inline-size: 3rem;
  max-inline-size: 100%;
  font-weight: 600;
  background: color-mix(in srgb, Canvas 94%, CanvasText);
}
button:enabled:is([data-squid-tone=primary], [aria-current=page]) { background: #3651ba; color: white }
button:enabled[data-squid-tone=danger] { background: #ac2434; color: white }
button:enabled[data-squid-tone=success] { background: #176745; color: white }
button:is([aria-pressed=true], [aria-current=page]) { text-decoration: underline .15em; text-underline-offset: .2em }
button:enabled:hover { cursor: pointer; box-shadow: inset 0 0 0 2px currentColor }
:disabled:is(button, textarea, select, input) { color: GrayText; cursor: not-allowed }
:focus-visible { outline: .1875rem solid Highlight; outline-offset: .125rem }
summary { cursor: pointer; min-block-size: 3rem; padding-block: .75rem }
""".strip()

_DATA_ATTRIBUTES = {
    scene.HtmlAttributeName.CONVERSATION_TYPES: "data-squid-conversation-types",
    scene.HtmlAttributeName.DISPLAY: "data-squid-display",
    scene.HtmlAttributeName.EMPHASIS: "data-squid-emphasis",
    scene.HtmlAttributeName.ENTITY_TYPE: "data-squid-entity-type",
    scene.HtmlAttributeName.SELECTION_MAX: "data-squid-max",
    scene.HtmlAttributeName.SELECTION_MIN: "data-squid-min",
    scene.HtmlAttributeName.TIME_STYLE: "data-squid-time-style",
    scene.HtmlAttributeName.TIMEZONE: "data-squid-timezone",
    scene.HtmlAttributeName.TONE: "data-squid-tone",
}
_VOID_TAGS = frozenset({scene.HtmlTag.BR, scene.HtmlTag.HR, scene.HtmlTag.IMG, scene.HtmlTag.INPUT})


class Renderer:
    """Draw a semantic HTML scene as a fragment or standalone document.

    The output contains action metadata but no browser behavior or transport. Text is
    escaped, Markdown is rendered through a limited inline token set, and external
    links and images require HTTP(S) URLs. Inline plan assets may become data URLs.

    CSS is trusted host configuration embedded verbatim in standalone output. An asset
    resolver receives scene metadata; its non-None result takes precedence over plan
    resources and is accepted only when it passes the URL filter.
    """

    def __init__(
        self,
        *,
        standalone: bool = False,
        title: str = "Squid UI",
        css: str = DEFAULT_CSS,
        asset_resolver: AssetResolver | None = None,
    ) -> None:
        self.standalone = standalone
        self.title = title
        self.css = css
        self.asset_resolver = asset_resolver

    def draw(
        self,
        document: scene.Scene[scene.HtmlBody],
        *,
        plan: PlanResult[scene.HtmlBody] | None = None,
    ) -> str:
        """Draw one planned HTML scene as a fragment or standalone document."""
        if document.protocol != scene.Codec.protocol:
            message = f"Renderer cannot draw scene protocol {document.protocol}"
            raise DrawInvariantError(message)
        if document.target_version != 1:
            message = f"Renderer cannot draw HTML target version {document.target_version}"
            raise DrawInvariantError(message)
        if not isinstance(document.body, scene.HtmlBody):
            message = f"HTML Renderer cannot draw a {type(document.body).__name__} body"
            raise DrawInvariantError(message)

        assets = AssetUrls(document.assets, plan, self.asset_resolver)
        pager_data = json.dumps(
            [pager.browser_state() for pager in document.pagers],
            separators=(",", ":"),
        )
        body = "".join(self._node(child, assets) for child in document.body.children)
        locale = document.body.locale
        locale_attribute = "" if locale is None else f' lang="{_attribute(locale)}"'
        root = (
            f'<main class="squid-document"{locale_attribute} data-squid-protocol="{document.protocol}" '
            f'data-squid-target="{_attribute(document.target)}" data-squid-pagers="{_attribute(pager_data)}">'
            f"{body}</main>"
        )
        if not self.standalone:
            return root
        document_locale = "und" if locale is None else locale
        return (
            f'<!doctype html><html lang="{_attribute(document_locale)}"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            f"<title>{escape(self.title)}</title><style>{self.css}</style></head><body>{root}</body></html>"
        )

    def _node(self, node: scene.HtmlNode, assets: AssetUrls, *, in_link: bool = False) -> str:
        if isinstance(node, scene.HtmlText):
            if node.markup is Markup.PLAIN:
                return escape(node.content)
            return markdown(node.content, links=not in_link)

        anchor = node.tag is scene.HtmlTag.A
        if anchor and in_link:
            # Browsers close the outer link when they see another anchor.
            return "".join(self._node(child, assets, in_link=True) for child in node.children)
        attributes = self._element_attributes(node, assets)
        tag = node.tag.value
        suffix = "" if not attributes else " " + " ".join(attributes)
        if node.tag in _VOID_TAGS:
            if node.children:
                message = f"void HTML element {tag!r} cannot have children"
                raise DrawInvariantError(message)
            return f"<{tag}{suffix}>"
        children = "".join(self._node(child, assets, in_link=in_link or anchor) for child in node.children)
        # HTML strips the first line break after a textarea start tag.
        if node.tag is scene.HtmlTag.TEXTAREA and children.startswith(("\n", "\r")):
            children = "\n" + children
        return f"<{tag}{suffix}>{children}</{tag}>"

    def _element_attributes(self, element: scene.HtmlElement, assets: AssetUrls) -> list[str]:
        ordinary = element.attributes
        link: str | None = None
        if element.url is not None or element.asset is not None:
            if element.tag not in (scene.HtmlTag.A, scene.HtmlTag.IMG):
                message = "HTML URL and asset references require an anchor or image element"
                raise DrawInvariantError(message)
            if element.url is not None:
                resolved = http_url(element.url.url)
            else:
                assert element.asset is not None
                resolved = assets.by_key(element.asset.key, element.asset.name, element.asset.media_type)
            if resolved is not None:
                attribute_name = "href" if element.tag is scene.HtmlTag.A else "src"
                link = f'{attribute_name}="{_attribute(resolved)}"'
            elif element.tag is scene.HtmlTag.A or element.asset is not None:
                ordinary = tuple(attr for attr in ordinary if attr.name is not scene.HtmlAttributeName.ARIA_DISABLED)
                if element.tag is scene.HtmlTag.IMG and element.asset is not None:
                    # A missing image with empty alt text collapses to zero size.
                    alt = scene.HtmlAttributeName.ALT
                    if not any(attr.name is alt and str(attr.value).strip() for attr in ordinary):
                        ordinary = tuple(attr for attr in ordinary if attr.name is not alt)
                        ordinary += (scene.HtmlAttribute(alt, element.asset.name),)
                link = 'aria-disabled="true"'

        attributes = list(self._attributes(ordinary))
        if element.action is not None:
            attributes.extend(
                (
                    f'data-squid-action="{_attribute(element.action.action)}"',
                    f'data-squid-mode="{element.action.mode.value}"',
                )
            )
        if element.route is not None:
            attributes.append(f'data-route-id="{_attribute(element.route.route_id)}"')
        if element.form is not None:
            attributes.append(f'data-squid-form="{_attribute(element.form.key)}"')
            if element.form.field_name is not None:
                attributes.append(f'data-squid-field="{_attribute(element.form.field_name)}"')
        if element.time is not None:
            if element.tag is not scene.HtmlTag.TIME:
                message = "HTML time references require a time element"
                raise DrawInvariantError(message)
            attributes.append(f'datetime="{_attribute(element.time.instant)}"')
            if element.time.timezone is not None:
                attributes.append(f'data-squid-timezone="{_attribute(element.time.timezone)}"')
            if element.time.style is not None:
                attributes.append(f'data-squid-time-style="{_attribute(element.time.style)}"')
        if element.colour is not None:
            attributes.append(f'style="--squid-accent:#{element.colour.value:06x}"')
        if link is not None:
            attributes.append(link)
        return attributes

    def _attributes(self, attributes: Iterable[scene.HtmlAttribute]) -> Iterable[str]:
        for attribute in attributes:
            name = _DATA_ATTRIBUTES.get(attribute.name, attribute.name.value)
            if attribute.name.is_boolean:
                if attribute.value:
                    yield name
                continue
            yield f'{name}="{_attribute(attribute.value)}"'


__all__ = ["DEFAULT_CSS", "AssetResolver", "Renderer"]
