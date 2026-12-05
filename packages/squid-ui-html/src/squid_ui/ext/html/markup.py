"""Draw Markdown as safe HTML.

`MarkdownHtml` draws CommonMark with raw HTML disabled and unsafe link schemes dropped.
Another dialect, such as Discord's in its preview, subclasses it with its own parser
rules and draws its extra token types before deferring to the shared cases.
"""

from html import escape

from markdown_it import MarkdownIt
from markdown_it.token import Token

from squid_ui.ext.html.safety import attribute as _attribute
from squid_ui.ext.html.safety import safe_url as _safe_url

_MARKDOWN = MarkdownIt("js-default", {"html": False, "linkify": False})


def _token_attribute(token: Token, name: str) -> str | None:
    value = token.attrGet(name)
    return value if isinstance(value, str) else None


class MarkdownHtml:
    """Parse Markdown and draw its tokens as escaped HTML."""

    def __init__(self, parser: MarkdownIt = _MARKDOWN) -> None:
        self.parser = parser

    def render(self, content: str, *, block: bool = False) -> str:
        """Draw ``content`` as block HTML, or as inline HTML without a wrapping paragraph."""
        parsed = self.parser.parse(content) if block else self.parser.parseInline(content)
        tokens = parsed if block else (() if not parsed else parsed[0].children or ())
        return "".join(self.token(token) for token in tokens)

    def children(self, token: Token) -> str:
        return "".join(self.token(child) for child in token.children or ())

    def token(self, token: Token) -> str:
        """Draw one token. A dialect handles its own token types before calling this."""
        return _markdown_token(self, token)


_HTML = MarkdownHtml()


def markdown(content: str, *, block: bool = False) -> str:
    """Draw CommonMark ``content`` as safe HTML."""
    return _HTML.render(content, block=block)


def _markdown_token(drawer: MarkdownHtml, token: Token) -> str:
    if token.type == "inline":
        return drawer.children(token)
    if token.type in {"fence", "code_block"}:
        return f"<pre><code>{escape(token.content)}</code></pre>"
    if token.tag in {"p", "blockquote", "ul", "ol", "li", "h1", "h2", "h3", "h4", "h5", "h6"}:
        return f"<{token.tag}>" if token.nesting == 1 else f"</{token.tag}>"
    if token.type == "hr":
        return "<hr>"
    match token.type:
        case "text":
            return escape(token.content)
        case "softbreak":
            return "\n"
        case "hardbreak":
            return "<br>"
        case "code_inline":
            return f"<code>{escape(token.content)}</code>"
        case "strong_open":
            return "<strong>"
        case "strong_close":
            return "</strong>"
        case "em_open":
            return "<em>"
        case "em_close":
            return "</em>"
        case "s_open":
            return "<s>"
        case "s_close":
            return "</s>"
        case "link_open":
            href = _token_attribute(token, "href")
            if href is None or (safe := _safe_url(href)) is None:
                return ""
            title = _token_attribute(token, "title")
            title_attribute = "" if title is None else f' title="{_attribute(title)}"'
            return f'<a href="{_attribute(safe)}" rel="noopener noreferrer"{title_attribute}>'
        case "link_close":
            return "</a>"
        case "image":
            source = _token_attribute(token, "src")
            if source is None or (safe := _safe_url(source)) is None:
                return escape(token.content)
            title = _token_attribute(token, "title")
            title_attribute = "" if title is None else f' title="{_attribute(title)}"'
            return f'<img src="{_attribute(safe)}" alt="{_attribute(token.content)}"{title_attribute}>'
        case _:
            if token.content:
                return escape(token.content)
            return escape(token.markup)


__all__ = ["MarkdownHtml", "markdown"]
