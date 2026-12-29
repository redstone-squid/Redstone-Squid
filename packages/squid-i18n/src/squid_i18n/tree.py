"""Immutable text structure and its serialization to Markdown."""

import re
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, replace
from functools import lru_cache

_BARE_URL = re.compile(r"https?://[^\s<>]+")
# Discord does not unescape backslashes in bare URLs, so encode what could format or mention.
_URL_ENCODING = str.maketrans({char: f"%{ord(char):02X}" for char in "*|~`\\[]@"})
_SPECIAL = re.compile(r"[\\`*_~|\[\]]|<(?=[^\s<])")
# Markers that only format at the start of a line.
_LINE_MARKER = re.compile(r"^([ \t]*)(#{1,3}(?=[ \t])|-#|>|[-+](?=[ \t])|\d+(?=\.[ \t]))", re.MULTILINE)
_UNSAFE_SCHEMES = ("javascript:", "vbscript:", "file:", "data:")


@dataclass(frozen=True, slots=True)
class Node:
    """A piece of text, an inline style, or a block with independently composed children.

    ``text`` is literal and gets escaped. ``source`` is authored and is repeated as written.
    ``markup`` holds the delimiter or prefix the node is written with.
    """

    kind: str
    content: str = ""
    children: tuple[Node, ...] = ()
    tag: str = ""
    attrs: tuple[tuple[str, str], ...] = ()
    markup: str = ""
    info: str = ""
    """A mention or timestamp as its author wrote it, a code block's language, or "written" on an authored style."""
    block: bool = False


def literal(content: str) -> Node:
    return Node("text", content)


def valid_link(destination: str) -> bool:
    """Whether a link destination is free of schemes that run code or read local files."""
    # Browsers ignore control characters and spaces within a scheme.
    return not re.sub(r"[\x00-\x20]", "", destination).lower().startswith(_UNSAFE_SCHEMES)


def escape_literal(content: str, *, line_start: bool = True) -> str:
    """Escape text so that Discord shows it as written."""
    content = _SPECIAL.sub(r"\\\g<0>", content)

    def mark(match: re.Match[str]) -> str:
        if not line_start and match.start() == 0:
            return match[0]
        # A number is escaped at the period that makes it a list item.
        return f"{match[0]}\\" if match[2].isdigit() else f"{match[1]}\\{match[2]}"

    return _LINE_MARKER.sub(mark, content)


def plain(node: Node) -> str:
    if node.kind in {"softbreak", "hardbreak"}:
        return "\n"
    if node.kind == "mention":
        return ("#" if dict(node.attrs)["kind"] == "channel" else "@") + node.content
    if node.kind == "emoji":
        return f":{node.content}:"
    if node.kind == "command":
        return f"/{node.content}"
    return "".join(plain(child) for child in node.children) if node.children else node.content


@dataclass(frozen=True, slots=True)
class CodeStyle:
    """The formatting a code block can show."""

    color: str | None = None
    background: str | None = None
    strong: bool = False
    underline: bool = False


def has_color(nodes: Sequence[Node]) -> bool:
    return any(node.kind == "colored" or has_color(node.children) for node in nodes)


def code_runs(nodes: Sequence[Node]) -> list[tuple[str, CodeStyle]]:
    """Split a code block's plain text wherever its style changes. Inner colours win."""
    runs: list[tuple[str, CodeStyle]] = []

    def add(text: str, style: CodeStyle) -> None:
        if runs and runs[-1][1] == style:
            runs[-1] = runs[-1][0] + text, style
        elif text:
            runs.append((text, style))

    def visit(node: Node, style: CodeStyle) -> None:
        if not has_color((node,)) and node.kind not in {"sequence", "strong", "u"}:
            add(plain(node), style)
            return
        match node.kind:
            case "colored":
                chosen = dict(node.attrs)
                style = replace(
                    style,
                    color=chosen.get("color", style.color),
                    background=chosen.get("background", style.background),
                )
            case "strong":
                style = replace(style, strong=True)
            case "u":
                style = replace(style, underline=True)
        for child in node.children:
            visit(child, style)

    for node in nodes:
        visit(node, CodeStyle())
    return runs


# Nodes whose text is a name, address or source rather than prose.
_OPAQUE = frozenset({"code_inline", "fence", "link"})


def restyle(nodes: Sequence[Node], pattern: re.Pattern[str], style: Node) -> tuple[Node, ...]:
    """Wrap each match in prose with a copy of ``style``, leaving code and links alone.

    Adjacent literal nodes are searched as one string, so a match can span a captured
    value. A match cannot cross a line break or the edge of existing formatting.
    """
    result: list[Node] = []
    run: list[str] = []
    kinds: set[str] = set()

    def flush() -> None:
        content = "".join(run)
        kind = "source" if "source" in kinds else "text"
        run.clear()
        kinds.clear()
        end = 0
        # Markdown has break nodes, but literal and translated values can
        # contain newlines. Give the pattern one line at a time in both cases.
        for line in re.finditer(r"[^\r\n]+", content):
            for match in pattern.finditer(line[0]):
                if not match[0]:
                    continue
                start = line.start() + match.start()
                if start > end:
                    result.append(Node(kind, content[end:start]))
                result.append(replace(style, children=(Node(kind, match[0]),)))
                end = line.start() + match.end()
        if end < len(content):
            result.append(Node(kind, content[end:]))

    def visit(items: Sequence[Node]) -> None:
        for node in items:
            if node.kind == "sequence":
                visit(node.children)
            elif node.kind in ("text", "source"):
                run.append(node.content)
                kinds.add(node.kind)
            else:
                flush()
                keep = node.kind in _OPAQUE or node.kind == style.kind or not node.children
                result.append(node if keep else replace(node, children=restyle(node.children, pattern, style)))

    visit(nodes)
    flush()
    return tuple(result)


def markdown(nodes: Sequence[Node], *, discord: bool = False, escape: Callable[[str], str] | None = None) -> str:
    """Serialize nodes as Discord Markdown, or without what only Discord understands.

    ``escape`` replaces the escaping of literal text.
    """
    # The callback can be stateful or own a mounted view. Cache its output,
    # never the callable or its owner.
    if escape is None:
        return _cached_markdown(tuple(nodes), discord)
    return _Writer(discord, escape).join(nodes)


@lru_cache(maxsize=2048)
def _cached_markdown(nodes: tuple[Node, ...], discord: bool) -> str:
    return _Writer(discord).join(nodes)


def _flatten(nodes: Sequence[Node]) -> Iterator[Node]:
    for node in nodes:
        if node.kind == "sequence":
            yield from _flatten(node.children)
        else:
            yield node


@dataclass(frozen=True, slots=True)
class _Writer:
    discord: bool
    escape: Callable[[str], str] | None = None

    def join(self, nodes: Sequence[Node], *, line_start: bool = True) -> str:
        """Write sibling nodes, putting blocks and Discord subtext on lines of their own."""
        written = ""
        broken = False
        for node in _flatten(nodes):
            # A code fence can sit within a line.
            own_line = (node.block and node.kind != "fence") or (node.kind == "subtext" and self.discord)
            at_start = written.endswith("\n") if written else line_start
            if own_line and written and not at_start:
                written = written.rstrip(" \t") + "\n"
                at_start = True
            content = self.write(node, line_start=at_start or broken)
            if not content:
                continue
            if broken and not content.startswith("\n"):
                content = "\n" + content.lstrip(" \t")
            # A subtext marker covers its whole line, so what follows needs a new one.
            broken = node.kind == "subtext" and self.discord
            written += content
        return written

    def write(self, node: Node, *, line_start: bool) -> str:
        attrs = dict(node.attrs)
        match node.kind:
            case "text":
                return self._literal(node.content, line_start=line_start)
            case "source" | "linebreak" | "softbreak":
                return node.content
            case "hardbreak":
                return "\n"
            case "escape":
                return node.markup
            case "strong" | "em" | "u" | "s" | "spoiler":
                return self._style(node, line_start=line_start)
            case "subtext":
                content = self.join(node.children, line_start=line_start)
                if not self.discord:
                    return content
                mark = node.markup or "-# "
                return "\n".join(mark + line if line.strip() else line for line in content.split("\n"))
            case "colored":
                if self.discord:
                    msg = "Discord can only show colored text inside a code block"
                    raise ValueError(msg)
                return self.join(node.children, line_start=line_start)
            case "code_inline":
                ticks = node.markup
                if ticks and ticks not in re.findall("`+", node.content):
                    return f"{ticks}{node.content}{ticks}"
                longest = max(map(len, re.findall("`+", node.content)), default=0)
                pad = " " if longest else ""
                ticks = "`" * (longest + 1)
                return f"{ticks}{pad}{node.content}{pad}{ticks}"
            case "fence":
                content = node.content.replace("```", "``\u200b`")
                return f"{node.markup}{content}{attrs['close']}"
            case "link":
                return self._link(node)
            case "mention":
                if not self.discord:
                    return self._literal(plain(node), line_start=line_start)
                prefix = {"user": "@", "role": "@&", "channel": "#"}[attrs["kind"]]
                return node.info or f"<{prefix}{node.content}>"
            case "command":
                return f"</{node.content}:{attrs['id']}>" if self.discord else f"`{plain(node)}`"
            case "emoji":
                if not self.discord:
                    return self._literal(plain(node), line_start=line_start)
                return f"<{attrs['animated']}:{node.content}:{attrs['id']}>"
            case "timestamp":
                if not self.discord:
                    return self._literal(node.content, line_start=line_start)
                return node.info or f"<t:{attrs['unix']}:{attrs['style']}>"
            case "discord_markup":
                return node.content if self.discord else self._literal(node.content, line_start=line_start)
            case _:
                # Blocks are their prefix followed by their content.
                return node.markup + self.join(node.children, line_start=True)

    def _style(self, node: Node, *, line_start: bool) -> str:
        content = self.join(node.children, line_start=line_start)
        mark = node.markup
        if not self.discord:
            if node.kind == "spoiler":
                return content
            # Only Discord has underline. Emphasis keeps it visible, even inside bold.
            if node.kind == "u":
                mark = "*"
        body = content if node.info == "written" else content.strip()
        if not body:
            return content
        # A captured value can put whitespace next to a delimiter, which
        # turns emphasis markers into visible punctuation.
        left, _, right = content.partition(body)
        return f"{left}{mark}{body}{mark}{right}"

    def _link(self, node: Node) -> str:
        attrs = dict(node.attrs)
        href = attrs["href"]
        if node.markup == "<":
            return f"<{href}>"
        label = "".join(map(plain, node.children))
        if self.discord and _BARE_URL.fullmatch(label) and _BARE_URL.fullmatch(href):
            # Discord prints [url](url) literally, but links a bare URL by itself.
            return href.translate(_URL_ENCODING)
        if re.search(r"[\s<>]", href) or href.count("(") != href.count(")"):
            href = re.sub(r"[\s<>()]", lambda match: f"%{ord(match[0]):02X}", href)
        title = "" if (text := attrs.get("title")) is None else ' "{}"'.format(text.replace('"', "'"))
        return f"[{self.join(node.children, line_start=False)}]({href}{title})"

    def _literal(self, content: str, *, line_start: bool) -> str:
        if not self.discord:
            return self._escaped(content, line_start=line_start)
        written: list[str] = []
        end = 0
        for url in _BARE_URL.finditer(content):
            # Punctuation after a URL belongs to the sentence.
            address = url[0].rstrip(".,:;\"')]")
            written.append(self._inert(content[end : url.start()], line_start=line_start and end == 0))
            written.append(address.translate(_URL_ENCODING))
            end = url.start() + len(address)
        written.append(self._inert(content[end:], line_start=line_start and end == 0))
        return "".join(written)

    def _inert(self, content: str, *, line_start: bool) -> str:
        """Escape literal text for Discord, where it must not mention anyone either."""
        content = content.replace("@", "@\u200b").replace("<#", "<\u200b#")
        return self._escaped(content, line_start=line_start)

    def _escaped(self, content: str, *, line_start: bool) -> str:
        if not content:
            return ""
        if self.escape is None:
            return escape_literal(content, line_start=line_start)
        # Adjacent text nodes can form a link even when neither is a link by itself.
        return re.sub(r"\\.|[\[\]]", lambda m: m[0] if m[0].startswith("\\") else "\\" + m[0], self.escape(content))


def formatted(node: Node) -> bool:
    return any(formatted(child) for child in node.children) if node.kind == "sequence" else node.kind != "text"
