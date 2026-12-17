"""Discord's Markdown dialect for the HTML preview: spoilers and subtext over CommonMark."""

from collections.abc import Sequence
from typing import override

from markdown_it import MarkdownIt
from markdown_it.rules_block import StateBlock
from markdown_it.rules_inline import StateInline
from markdown_it.token import Token

from squid_ui.ext.html.markup import MarkdownHtml


def _flatten_spoilers(tokens: Sequence[Token]) -> list[Token]:
    """Merge nested spoilers into one reveal control and keep the outer link target."""
    parts: list[Token] = []
    for token in tokens:
        if token.type == "spoiler":
            parts.extend(child for child in token.children or () if child.tag != "a")
        else:
            parts.append(token)
    return parts


def _delimited(state: StateInline, silent: bool, marker: str, kind: str) -> bool:
    """Parse `marker`-delimited inline content into one `kind` token holding its children."""
    start = state.pos
    if not state.src.startswith(marker, start):
        return False
    state.pos += len(marker)
    # Let the inline parser skip escapes and code spans while looking for the closer.
    while state.pos < state.posMax:
        if state.src.startswith(marker, state.pos):
            end = state.pos
            if not silent:
                token = state.push(kind, "", 0)
                children = state.md.parseInline(state.src[start + len(marker) : end], state.env)[0].children or []
                token.children = _flatten_spoilers(children) if kind == "spoiler" else children
            state.pos = end + len(marker)
            return True
        state.md.inline.skipToken(state)
    state.pos = start
    return False


def _spoiler(state: StateInline, silent: bool) -> bool:
    return _delimited(state, silent, "||", "spoiler")


def _underline(state: StateInline, silent: bool) -> bool:
    # Discord reads a doubled underscore as underline, where CommonMark reads bold.
    return _delimited(state, silent, "__", "underline")


def _subtext(state: StateBlock, start: int, end: int, silent: bool) -> bool:
    pos = state.bMarks[start] + state.tShift[start]
    if state.is_code_block(start) or not state.src.startswith("-# ", pos):
        return False
    if silent:
        return True
    state.line = start + 1
    state.push("subtext_open", "", 1)
    token = state.push("inline", "", 0)
    token.content = state.src[pos + 3 : state.eMarks[start]]
    token.map = [start, state.line]
    token.children = []
    state.push("subtext_close", "", -1)
    return True


def _parser() -> MarkdownIt:
    parser = MarkdownIt("js-default", {"html": False, "linkify": False})
    parser.inline.add_terminator_char("|")
    parser.inline.ruler.before("text", "spoiler", _spoiler)
    parser.inline.ruler.before("emphasis", "underline", _underline)
    parser.block.ruler.before("paragraph", "subtext", _subtext, {"alt": ["paragraph"]})
    return parser


class DiscordMarkdownHtml(MarkdownHtml):
    """Draw Discord Markdown, with subtext and keyboard-accessible text spoilers."""

    def __init__(self) -> None:
        super().__init__(_parser())

    @staticmethod
    def _conceal(content: str) -> str:
        return (
            '<label class="squid-text-spoiler"><input type="checkbox" aria-label="Reveal spoiler">'
            f'<span class="squid-text-spoiler__content">{content}</span></label>'
        )

    @override
    def _link(self, opening: Token, label: Sequence[Token]) -> str:
        if not any(child.type == "spoiler" for child in label):
            return super()._link(opening, label)
        # Reveal the entire link before it can receive focus.
        return self._conceal(super()._link(opening, _flatten_spoilers(label)))

    @override
    def token(self, token: Token) -> str:
        match token.type:
            case "subtext_open":
                return '<p class="squid-subtext">'
            case "subtext_close":
                return "</p>"
            case "spoiler":
                return self._conceal(self.children(token))
            case "underline":
                return f"<u>{self.children(token)}</u>"
            case _:
                return super().token(token)


DISCORD_MARKDOWN = DiscordMarkdownHtml()
