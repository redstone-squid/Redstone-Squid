"""Discord's Markdown dialect for the HTML preview: spoilers and subtext over CommonMark."""

from typing import override

from markdown_it import MarkdownIt
from markdown_it.rules_block import StateBlock
from markdown_it.rules_inline import StateInline
from markdown_it.token import Token

from squid_ui.ext.html.markup import MarkdownHtml


def _spoiler(state: StateInline, silent: bool) -> bool:
    start = state.pos
    if not state.src.startswith("||", start):
        return False
    state.pos += 2
    # Let the inline parser skip escapes and code spans while looking for the closer.
    while state.pos < state.posMax:
        if state.src.startswith("||", state.pos):
            end = state.pos
            if not silent:
                token = state.push("spoiler", "", 0)
                token.children = state.md.parseInline(state.src[start + 2 : end], state.env)[0].children
            state.pos = end + 2
            return True
        state.md.inline.skipToken(state)
    state.pos = start
    return False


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
    parser.block.ruler.before("paragraph", "subtext", _subtext, {"alt": ["paragraph"]})
    return parser


class DiscordMarkdownHtml(MarkdownHtml):
    """Draw Discord Markdown, with subtext and keyboard-accessible text spoilers."""

    def __init__(self) -> None:
        super().__init__(_parser())

    @override
    def token(self, token: Token) -> str:
        match token.type:
            case "subtext_open":
                return '<p class="squid-subtext">'
            case "subtext_close":
                return "</p>"
            case "spoiler":
                return (
                    '<label class="squid-text-spoiler"><input type="checkbox" aria-label="Reveal spoiler">'
                    f'<span class="squid-text-spoiler__content">{self.children(token)}</span></label>'
                )
            case _:
                return super().token(token)


DISCORD_MARKDOWN = DiscordMarkdownHtml()
