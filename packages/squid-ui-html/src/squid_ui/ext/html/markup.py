"""Draw Markdown as safe HTML.

`MarkdownHtml` draws CommonMark with raw HTML disabled and unsafe link schemes dropped.
Another dialect, such as Discord's in its preview, subclasses it with its own parser
rules and draws its extra token types before deferring to the shared cases.
"""

from collections.abc import Iterable, Sequence
from html import escape
from itertools import takewhile

from markdown_it import MarkdownIt
from markdown_it.token import Token

from squid_ui.content.assets import http_url
from squid_ui.ext.html.safety import attribute as _attribute

_MARKDOWN = MarkdownIt("js-default", {"html": False, "linkify": False})
_PAIRED_TAGS = frozenset(
    [
        "p",
        "blockquote",
        "ul",
        "ol",
        "li",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "table",
        "thead",
        "tbody",
        "tr",
        "th",
        "td",
        "strong",
        "em",
        "s",
    ]
)


def _token_attribute(token: Token, name: str) -> str | None:
    value = token.attrGet(name)
    return value if isinstance(value, str) else None


class MarkdownHtml:
    """Parse Markdown and draw its tokens as escaped HTML."""

    def __init__(self, parser: MarkdownIt = _MARKDOWN, *, links: bool = True) -> None:
        self.parser = parser
        self.links = links

    def render(self, content: str, *, block: bool = False) -> str:
        """Draw ``content`` as block HTML, or as inline HTML without a wrapping paragraph."""
        parsed = self.parser.parse(content) if block else self.parser.parseInline(content)
        tokens = parsed if block else (() if not parsed else parsed[0].children or ())
        return self._render(tokens)

    def children(self, token: Token) -> str:
        return self._render(token.children or ())

    def _render(self, tokens: Iterable[Token]) -> str:
        # Markdown links cannot nest. Handle their labels together so a
        # dialect can keep interactive markup outside the anchor.
        source = iter(tokens)
        parts: list[str] = []
        for token in source:
            if token.type == "link_open":
                label = tuple(takewhile(lambda child: child.type != "link_close", source))
                parts.append(self._link(token, label))
            else:
                parts.append(self.token(token))
        return "".join(parts)

    def _link(self, opening: Token, label: Sequence[Token]) -> str:
        content = "".join(self.token(child) for child in label)
        if not self.links:
            return content
        if not any(child.content.strip() for child in label):
            url = _token_attribute(opening, "href")
            if url is not None and (safe := http_url(url)) is not None:
                title = _token_attribute(opening, "title")
                content += escape((title or "").strip() or safe)
        return f"{self.token(opening)}{content}</a>"

    def token(self, token: Token) -> str:
        """Draw one token. A dialect handles its own token types before calling this."""
        if token.hidden or (not self.links and token.tag == "a"):
            return ""
        if token.type == "inline":
            return self.children(token)
        if token.type in {"fence", "code_block"}:
            return f"<pre><code>{escape(token.content)}</code></pre>"
        if token.type == "ordered_list_open" and isinstance(start := token.attrGet("start"), int):
            return f'<ol start="{start}">'
        if token.nesting and token.tag in _PAIRED_TAGS:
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
            case "link_open" | "image":
                image = token.type == "image"
                url = _token_attribute(token, "src" if image else "href")
                if url is None or (safe := http_url(url)) is None:
                    return escape(token.content) if image else '<a aria-disabled="true">'
                title = _token_attribute(token, "title")
                title_attribute = "" if title is None else f' title="{_attribute(title)}"'
                if image:
                    return f'<img src="{_attribute(safe)}" alt="{_attribute(token.content)}"{title_attribute}>'
                return f'<a href="{_attribute(safe)}" rel="noopener noreferrer"{title_attribute}>'
            case "link_close":
                return "</a>"
            case _:
                if token.content:
                    return escape(token.content)
                return escape(token.markup)


_HTML = MarkdownHtml()
_LINK_LABEL = MarkdownHtml(links=False)


def markdown(content: str, *, block: bool = False, links: bool = True) -> str:
    """Draw CommonMark as safe HTML, omitting anchor tags inside link labels."""
    return (_HTML if links else _LINK_LABEL).render(content, block=block)


__all__ = ["MarkdownHtml", "markdown"]
