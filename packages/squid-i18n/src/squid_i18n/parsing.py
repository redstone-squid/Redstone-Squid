"""Parse Discord's Markdown dialect into `tree.Node` structure.

Discord's dialect is line based and is not CommonMark. Anything that is not recognised stays
as literal text, so no input fails to parse. Every node keeps the delimiters it was written
with, which lets Discord output repeat the author's text exactly.
"""

import re
from collections.abc import Sequence
from datetime import UTC, datetime
from functools import lru_cache

from squid_i18n.tree import Node, escape_literal, literal, plain, valid_link

# Styles and lists nested deeper than this stay as text, so no input can exhaust the stack.
_MAX_DEPTH = 16

# Captured nodes stand in the source as single private-use characters, which no rule treats specially.
_SLOT_BASE = 0x100000

_HEADING = re.compile(r"(#{1,3}[ \t]+)(?=\S)")
_SUBTEXT = re.compile(r"(-#[ \t]+)(?=\S)")
_QUOTE_REST = re.compile(r"[ \t]*>>> ")
_QUOTE_LINE = re.compile(r"[ \t]*> ")
_ITEM = re.compile(r"([ \t]*)(?:[-*]|(\d{1,9})\.)[ \t]+(?=\S)")

_INLINE = re.compile(
    r"""
    (?P<fence>```(?:(?P<language>[\w+\-.#]+)(?=\n))?(?P<body>[\s\S]*?)```)
    | (?P<code>(?<!`)(?P<ticks>`+)(?!`)(?P<span>[\s\S]*?[^`])(?P=ticks)(?!`))
    | (?P<escape>\\(?P<escaped>[^0-9A-Za-z\s]))
    | (?P<link>\[(?P<label>(?:\\.|\[[^\]\n]*\]|[^\[\]\\])*)\]\(
        (?P<destination>[ \t]*(?:<[^<>\n]*>|(?:[^\s()]|\([^\s()]*\))+)(?:[ \t]+"[^"\n]*")?[ \t]*)\))
    | (?P<autolink><(?P<address>[a-zA-Z][a-zA-Z0-9+.\-]*://[^\s<>]+)>)
    | (?P<url>https?://[^\s<>]*[^\s<>.,:;"')\]])
    | (?P<mention><@(?P<mention_kind>[!&]?)(?P<mention_id>\d+)>|<\#(?P<channel>\d+)>)
    | (?P<emoji><(?P<animated>a?):(?P<emoji_name>\w+):(?P<emoji_id>\d+)>)
    | (?P<time><t:(?P<unix>-?\d{1,11})(?::(?P<time_style>[tTdDfFsSR]))?>)
    | (?P<command></(?P<command_name>[\w\- ]+):(?P<command_id>\d+)>)
    """,
    re.VERBOSE,
)
# Tried in order where no token above starts. Triple markers resolve to emphasis inside strong or underline.
_STYLES: tuple[tuple[str, str, re.Pattern[str]], ...] = (
    ("spoiler", "||", re.compile(r"\|\|([\s\S]+?)\|\|")),
    ("strong", "**", re.compile(r"\*\*((?:\\[\s\S]|[^\\])+?)\*\*(?!\*)")),
    ("u", "__", re.compile(r"__((?:\\[\s\S]|[^\\])+?)__(?!_)")),
    ("s", "~~", re.compile(r"~~(?=\S)((?:\\[\s\S]|[^\\])*?[^\s\\])~~")),
    ("em", "_", re.compile(r"(?<![^\W_])_((?:__|\\[\s\S]|[^\\_])+?)_(?![^\W_])")),
    ("em", "*", re.compile(r"\*(?=[^\s*]|\*\*)((?:\\[\s\S]|\*\*|\s+(?:\*\*|[^\s*\\])|[^\s*\\])+?)\*(?!\*)")),
)
_TAGS = {"strong": "strong", "em": "em", "u": "u", "s": "s", "spoiler": "span"}
# Characters that can begin an inline rule. Text between them is copied in one step.
_SPECIAL = re.compile(r"[`\\\[<|*_~\n]|https?://")


def parse(parts: Sequence[str | Node]) -> tuple[Node, ...]:
    """Parse the authored strings, keeping captured nodes whole and uninterpreted."""
    return _parse(tuple(parts))


@lru_cache(maxsize=2048)
def _parse(parts: tuple[str | Node, ...]) -> tuple[Node, ...]:
    slots: dict[str, Node] = {}
    source: list[str] = []
    for part in parts:
        if isinstance(part, str):
            source.append(part.replace("\r\n", "\n"))
        else:
            marker = chr(_SLOT_BASE + len(slots))
            slots[marker] = part
            source.append(marker)
    return _Parser(slots).blocks("".join(source))


class _Parser:
    def __init__(self, slots: dict[str, Node]) -> None:
        self.slots = slots
        self.depth = 0
        self.quoted = False
        self._slot = re.compile(f"([{''.join(slots)}])") if slots else None

    def blocks(self, source: str) -> tuple[Node, ...]:
        """Split ``source`` into line blocks, parsing the lines between them as one inline run.

        Styles can span lines, so consecutive ordinary lines are parsed together.
        """
        nodes: list[Node] = []
        run: list[str] = []
        lines = source.split("\n")
        index = 0
        fenced = False

        def flush() -> None:
            if run:
                nodes.extend(self.inline("".join(run)))
                run.clear()

        while index < len(lines):
            line = lines[index]
            newline = index + 1 < len(lines)
            if not (fenced or self.quoted) and (match := _QUOTE_REST.match(line)):
                flush()
                rest = "\n".join([line[match.end() :], *lines[index + 1 :]])
                # Quotes do not nest.
                self.quoted = True
                nodes.append(_block("blockquote", "blockquote", match[0], self.blocks(rest)))
                self.quoted = False
                return tuple(nodes)
            block: Node | None = None
            if not fenced:
                if match := _HEADING.match(line):
                    level = match[1].count("#")
                    block = _block("heading", f"h{level}", match[1], self.inline(line[match.end() :]))
                elif match := _SUBTEXT.match(line):
                    block = _block("subtext", "small", match[1], self.inline(line[match.end() :]))
                elif not self.quoted and _QUOTE_LINE.match(line):
                    block, index = self._quote(lines, index)
                    newline = index + 1 < len(lines)
                elif _ITEM.match(line):
                    block, index = self._list(lines, index)
                    newline = index + 1 < len(lines)
            if block is None:
                # A line inside a code fence is never a block of its own.
                fenced ^= line.count("```") % 2 == 1
                run.append(line + "\n" if newline else line)
            else:
                flush()
                nodes.append(block)
                if newline:
                    nodes.append(_linebreak())
            index += 1
        flush()
        return tuple(nodes)

    def _quote(self, lines: list[str], index: int) -> tuple[Node, int]:
        """Join consecutive quoted lines, returning the quote and the last line it used."""
        children: list[Node] = []
        while True:
            match = _QUOTE_LINE.match(lines[index])
            assert match is not None
            if children:
                children.append(_linebreak())
            children.append(
                Node("quote_line", children=self.inline(lines[index][match.end() :]), tag="div", markup=match[0])
            )
            if index + 1 == len(lines) or not _QUOTE_LINE.match(lines[index + 1]):
                return _block("blockquote", "blockquote", "", tuple(children)), index
            index += 1

    def _list(self, lines: list[str], index: int) -> tuple[Node, int]:
        """Read a list and the lists indented under its items."""
        first = _ITEM.match(lines[index])
        assert first is not None
        indent = len(first[1])
        ordered = first[2] is not None
        items: list[Node] = []
        while True:
            match = _ITEM.match(lines[index])
            assert match is not None
            children = list(self.inline(lines[index][match.end() :]))
            while index + 1 < len(lines):
                following = _ITEM.match(lines[index + 1])
                if following is None or len(following[1]) <= indent or self.depth >= _MAX_DEPTH:
                    break
                self.depth += 1
                nested, index = self._list(lines, index + 1)
                self.depth -= 1
                children += _linebreak(), nested
            items.append(Node("list_item", children=tuple(children), tag="li", markup=match[0], block=True))
            following = _ITEM.match(lines[index + 1]) if index + 1 < len(lines) else None
            if following is None or len(following[1]) < indent or (following[2] is not None) is not ordered:
                break
            items.append(_linebreak())
            index += 1
        attrs = (("start", first[2]),) if ordered and first[2] != "1" else ()
        kind, tag = ("ordered_list", "ol") if ordered else ("bullet_list", "ul")
        return Node(kind, children=tuple(items), tag=tag, attrs=attrs, block=True), index

    def inline(self, source: str) -> tuple[Node, ...]:
        """Parse the styles, links and references within a block."""
        nodes: list[Node] = []
        text: list[str] = []
        position = 0

        def flush() -> None:
            content = "".join(text)
            text.clear()
            if content:
                nodes.extend(self._text(content))

        while position < len(source):
            special = _SPECIAL.search(source, position)
            if special is None:
                text.append(source[position:])
                break
            text.append(source[position : special.start()])
            position = special.start()
            if source[position] == "\n":
                flush()
                nodes.append(Node("softbreak", "\n"))
                position += 1
            elif (match := _INLINE.match(source, position)) and (node := self._token(match)) is not None:
                flush()
                nodes.append(node)
                position = match.end()
            elif styled := self._style(source, position):
                flush()
                node, position = styled
                nodes.append(node)
            else:
                # An unmatched run of markers stays together, so "**" cannot open a single "*".
                end = position + 1
                while end < len(source) and source[end] == source[position] and source[position] in "*_~|`":
                    end += 1
                run = source[position:end]
                inside_word = (
                    run == "_" and source[position - 1 : position].isalnum() and source[end : end + 1].isalnum()
                )
                if run[0] in "*_~|`[" and not inside_word:
                    flush()
                    nodes.append(literal(run))
                else:
                    text.append(run)
                position = end
        flush()
        return tuple(nodes)

    def _style(self, source: str, position: int) -> tuple[Node, int] | None:
        if self.depth >= _MAX_DEPTH:
            return None
        for kind, marker, pattern in _STYLES:
            if match := pattern.match(source, position):
                self.depth += 1
                children = self.inline(match[1])
                self.depth -= 1
                # Authored spacing is kept; a captured value's may have to move outside the markers.
                captured = any(char in self.slots for char in match[1])
                info = "" if captured else "written"
                return Node(kind, children=children, tag=_TAGS[kind], markup=marker, info=info), match.end()
        return None

    def _token(self, match: re.Match[str]) -> Node | None:
        """Build the node for a token, or None to leave its text for the other rules."""
        match match.lastgroup:
            case "fence":
                body = match["body"]
                opening = "```" + (match["language"] or "")
                content = body.removeprefix("\n")
                opening += body[: len(body) - len(content)]
                closing = "\n" if content.endswith("\n") else ""
                content = self._restore(content.removesuffix("\n"))
                attrs = (("close", closing + "```"),)
                return Node(
                    "fence", content, tag="code", attrs=attrs, markup=opening, info=match["language"] or "", block=True
                )
            case "code":
                return Node("code_inline", self._restore(match["span"]), tag="code", markup=match["ticks"])
            case "escape":
                return Node("escape", match["escaped"], markup=match[0])
            case "link":
                destination = match["destination"].strip()
                title = None
                if quoted := re.search(r'[ \t]+"([^"]*)"$', destination):
                    destination, title = destination[: quoted.start()], quoted[1]
                href = self._restore(destination.removeprefix("<").removesuffix(">"))
                if not valid_link(href):
                    return None
                attrs = (("href", href),) if title is None else (("href", href), ("title", self._restore(title)))
                if self.depth >= _MAX_DEPTH:
                    return None
                self.depth += 1
                label = self.inline(match["label"])
                self.depth -= 1
                return Node("link", children=label, tag="a", attrs=attrs)
            case "autolink":
                href = self._restore(match["address"])
                if not valid_link(href):
                    return None
                return Node("link", children=(literal(href),), tag="a", attrs=(("href", href),), markup="<")
            case "url":
                # A URL's underscores and asterisks are not formatting. One holding a captured
                # value is literal, so that the value cannot become markup.
                address = self._restore(match[0])
                return Node("source", address) if address == match[0] else literal(address)
            case "mention":
                if channel := match["channel"]:
                    return Node("mention", channel, attrs=(("kind", "channel"),), info=match[0])
                kind = "role" if match["mention_kind"] == "&" else "user"
                return Node("mention", match["mention_id"], attrs=(("kind", kind),), info=match[0])
            case "emoji":
                attrs = (("id", match["emoji_id"]), ("animated", match["animated"]))
                return Node("emoji", match["emoji_name"], attrs=attrs)
            case "time":
                try:
                    moment = datetime.fromtimestamp(int(match["unix"]), UTC).isoformat()
                except ValueError, OverflowError, OSError:
                    return None
                attrs = (("unix", match["unix"]), ("style", match["time_style"] or "f"))
                return Node("timestamp", moment, attrs=attrs, info=match[0])
            case "command":
                return Node("command", match["command_name"], attrs=(("id", match["command_id"]),))
        return None

    def _text(self, content: str) -> tuple[Node, ...]:
        """Turn authored text into nodes, putting captured nodes back where their markers are."""
        result: list[Node] = []
        for piece in self._slot.split(content) if self._slot else (content,):
            if piece in self.slots:
                result.append(self.slots[piece])
            elif piece:
                # Text that literal output would change has to be repeated as written.
                changed = escape_literal(piece) != piece or "@" in piece or "<" in piece
                result.append(Node("source", piece) if changed else literal(piece))
        return tuple(result)

    def _restore(self, content: str) -> str:
        """Put captured values back into text that holds no nodes, such as code or a destination."""
        for marker, node in self.slots.items():
            content = content.replace(marker, plain(node))
        return content


def _block(kind: str, tag: str, markup: str, children: tuple[Node, ...]) -> Node:
    return Node(kind, children=children, tag=tag, markup=markup, block=True)


def _linebreak() -> Node:
    return Node("linebreak", "\n")
