"""Immutable text structure and library-backed Markdown parsing and serialization."""

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from functools import lru_cache
from html import unescape
from types import SimpleNamespace

from markdown_it import MarkdownIt
from markdown_it.token import Token
from mdformat.plugins import PARSER_EXTENSIONS
from mdformat.renderer import MDRenderer, RenderContext, RenderTreeNode

# Rule configuration is fixed. Each parse owns its tokens and environment.
_MARKDOWN = MarkdownIt("commonmark", {"html": False}).enable(["strikethrough", "table"])
# Discord subtext is not CommonMark, so an authored marker would print escaped.
_SUBTEXT = re.compile(r"^[ \t]*-#", re.MULTILINE)
_BARE_URL = re.compile(r"https?://[^\s<>]+")
# Discord does not unescape backslashes in bare URLs, so encode what could format or mention.
_URL_ENCODING = str.maketrans({char: f"%{ord(char):02X}" for char in "*|~`\\[]@"})


@dataclass(frozen=True, slots=True)
class Node:
    """A literal, inline style, or block with independently composed children.

    A hidden paragraph belongs to a list whose items have no blank lines between them.
    """

    kind: str
    content: str = ""
    children: tuple[Node, ...] = ()
    tag: str = ""
    attrs: tuple[tuple[str, str], ...] = ()
    markup: str = ""
    info: str = ""
    block: bool = False
    hidden: bool = False


def literal(content: str) -> Node:
    return Node("text", content)


def parse(parts: Sequence[str | Node]) -> tuple[Node, ...]:
    return _parse(tuple(parts))


@lru_cache(maxsize=2048)
def _parse(parts: tuple[str | Node, ...]) -> tuple[Node, ...]:
    """Parse only authored strings, inserting captured nodes after parsing."""
    prefix = "squidTextSlot"
    authored = "".join(part for part in parts if isinstance(part, str))
    # Markdown resolves character references before we restore captured nodes.
    decoded = unescape(authored)
    while prefix in authored or prefix in decoded:
        prefix += "X"
    slots: dict[str, Node] = {}
    source: list[str] = []
    for part in parts:
        if isinstance(part, str):
            source.append(part)
        else:
            marker = f"{prefix}{len(slots)}End"
            slots[marker] = part
            source.append(marker)
    if _SUBTEXT.search("".join(source)):
        msg = "Markdown has no Discord subtext (-#). Put small print in a note instead"
        raise ValueError(msg)
    pattern = re.compile("(" + "|".join(map(re.escape, slots)) + ")") if slots else None

    def substitute(content: str) -> tuple[Node, ...]:
        return tuple(
            slots[part] if part in slots else literal(part)
            for part in (pattern.split(content) if pattern else [content])
            if part
        )

    def freeze(tokens: Sequence[Token]) -> tuple[Node, ...]:
        roots: list[Node] = []
        stack: list[tuple[Token, list[Node]]] = []
        for token in tokens:
            for key, value in token.attrs.items():
                if any(marker in str(value) for marker in slots):
                    destination = "".join(plain(node) for node in substitute(str(value)))
                    if key in {"href", "src"} and not valid_link(destination):
                        msg = "Unsafe Markdown destination"
                        raise ValueError(msg)
                    token.attrs[key] = destination
            if token.nesting == 1:
                stack.append((token, roots))
                roots = []
                continue
            if token.nesting == -1:
                opening, parent = stack.pop()
                parent.append(
                    Node(
                        opening.type.removesuffix("_open"),
                        children=tuple(roots),
                        tag=opening.tag,
                        attrs=tuple((key, str(value)) for key, value in opening.attrs.items()),
                        markup=opening.markup,
                        block=opening.block,
                        hidden=opening.hidden,
                    )
                )
                roots = parent
                continue
            # Older markdown-it-py leaves decoded entities and escapes as
            # text_special tokens inside image descriptions.
            if token.type in {"text", "text_special"}:
                roots.extend(substitute(token.content))
            else:
                children = freeze(token.children) if token.children is not None else ()
                content = token.content
                if token.type in {"code_inline", "fence", "code_block"}:
                    content = "".join(plain(node) for node in substitute(content))
                if token.type == "fence" and prefix in token.info:
                    info = "".join(plain(node) for node in substitute(token.info))
                    if any(char in info for char in "\r\n`"):
                        msg = "Markdown fence information must be a single line without backticks"
                        raise ValueError(msg)
                    token.info = info
                attrs = tuple((key, str(value)) for key, value in token.attrs.items())
                if any(marker in value for _, value in attrs for marker in slots):
                    msg = "Use a link constructor for dynamic destinations"
                    raise ValueError(msg)
                roots.append(
                    Node(token.type, content, children, token.tag, attrs, token.markup, token.info, token.block)
                )
        return tuple(roots)

    parsed = _MARKDOWN.parse("".join(source))
    nodes = freeze(parsed)
    if len(nodes) == 1 and nodes[0].kind == "paragraph":
        return nodes[0].children[0].children
    return nodes


_LINE_BLOCKS = frozenset({"paragraph", "heading"})


def plain(node: Node) -> str:
    if node.kind in {"softbreak", "hardbreak"}:
        return "\n"
    if node.kind == "mention":
        return ("#" if dict(node.attrs)["kind"] == "channel" else "@") + node.content
    if node.kind == "emoji":
        return f":{node.content}:"
    if node.kind == "command":
        return f"/{node.content}"
    content = "".join(plain(child) for child in node.children) if node.children else node.content
    return content + "\n" if node.kind in _LINE_BLOCKS else content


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
        if node.kind in _LINE_BLOCKS:
            add("\n", style)

    for node in nodes:
        visit(node, CodeStyle())
    return runs


# Nodes whose text is a name, address or source rather than prose.
_OPAQUE = frozenset({"code_inline", "code_block", "fence", "link", "image"})


def restyle(nodes: Sequence[Node], pattern: re.Pattern[str], style: Node) -> tuple[Node, ...]:
    """Wrap each match in prose with a copy of ``style``, leaving code and links alone.

    Adjacent literal nodes are searched as one string, so a match can span a captured
    value. A match cannot cross a line break or the edge of existing formatting.
    """
    result: list[Node] = []
    run: list[str] = []

    def flush() -> None:
        content = "".join(run)
        run.clear()
        end = 0
        # Markdown has break nodes, but literal and translated values can
        # contain newlines. Give the pattern one line at a time in both cases.
        for line in re.finditer(r"[^\r\n]+", content):
            for match in pattern.finditer(line[0]):
                if not match[0]:
                    continue
                start = line.start() + match.start()
                if start > end:
                    result.append(literal(content[end:start]))
                result.append(replace(style, children=(literal(match[0]),)))
                end = line.start() + match.end()
        if end < len(content):
            result.append(literal(content[end:]))

    def visit(items: Sequence[Node]) -> None:
        for node in items:
            if node.kind == "sequence":
                visit(node.children)
            elif node.kind == "text":
                run.append(node.content)
            else:
                flush()
                keep = node.kind in _OPAQUE or node.kind == style.kind or not node.children
                result.append(node if keep else replace(node, children=restyle(node.children, pattern, style)))

    visit(nodes)
    flush()
    return tuple(result)


def valid_link(destination: str) -> bool:
    return _MARKDOWN.validateLink(destination)


def _discord_url(url: str) -> Node:
    return Node("html_inline", url.translate(_URL_ENCODING))


def _destination_nodes(nodes: Sequence[Node], discord: bool, escape: Callable[[str], str] | None) -> tuple[Node, ...]:
    result: list[Node] = []
    for node in nodes:
        if discord and node.kind == "text" and (urls := list(_BARE_URL.finditer(node.content))):
            pieces: list[Node] = []
            end = 0
            for url in urls:
                # Punctuation after a URL belongs to the sentence.
                address = url[0].rstrip(".,:;\"')]")
                pieces += literal(node.content[end : url.start()]), _discord_url(address)
                end = url.start() + len(address)
            pieces.append(literal(node.content[end:]))
            result.extend(_destination_nodes([piece for piece in pieces if piece.content], discord, escape))
            continue
        if discord and node.kind == "colored":
            msg = "Discord can only show colored text inside a code block"
            raise ValueError(msg)
        if not discord and node.kind == "u":
            # CommonMark has no underline. Emphasis keeps it visible, even inside bold.
            node = replace(node, kind="em", tag="em", markup="*")
        elif not discord and node.kind in {"subtext", "spoiler", "colored"}:
            node = Node("sequence", children=node.children)
        if node.kind == "image":
            # mdformat's image renderer drops code spans and hard breaks,
            # and leaves literal brackets unescaped. An image is a link
            # prefixed with !, so use the ordinary link renderer for its label.
            attrs = dict(node.attrs)
            attrs["href"] = attrs.pop("src")
            result.append(Node("html_inline", "!"))
            node = Node("link", children=node.children, tag="a", attrs=tuple(attrs.items()))
        if node.kind == "mention":
            prefix = {"user": "@", "role": "@&", "channel": "#"}[dict(node.attrs)["kind"]]
            node = Node("html_inline", f"<{prefix}{node.content}>") if discord else literal(plain(node))
        elif node.kind == "command":
            attrs = dict(node.attrs)
            node = (
                Node("html_inline", f"</{node.content}:{attrs['id']}>")
                if discord
                else Node("code_inline", plain(node), tag="code", markup="`")
            )
        elif node.kind == "discord_markup":
            node = Node("html_inline", node.content) if discord else literal(node.content)
        elif node.kind == "emoji":
            attrs = dict(node.attrs)
            node = (
                Node("html_inline", f"<{attrs['animated']}:{node.content}:{attrs['id']}>")
                if discord
                else literal(plain(node))
            )
        elif node.kind == "timestamp":
            attrs = dict(node.attrs)
            node = Node("html_inline", f"<t:{attrs['unix']}:{attrs['style']}>") if discord else literal(node.content)
        elif (
            discord
            and node.kind == "link"
            and _BARE_URL.fullmatch("".join(map(plain, node.children)))
            and _BARE_URL.fullmatch(destination := dict(node.attrs)["href"])
        ):
            # Discord prints [url](url) literally, but links a bare URL by itself.
            node = _discord_url(destination)
        else:
            content = node.content.replace("\0", "\ufffd")
            if discord and node.kind == "text":
                content = content.replace("@", "@\u200b").replace("<#", "<\u200b#")
            children = _destination_nodes(node.children, discord, escape) if node.children else ()
            if content != node.content or children != node.children:
                node = replace(node, content=content, children=children)
        if escape is not None and node.kind == "text":
            escaped = escape(node.content)
            # A custom escaper bypasses mdformat's literal renderer. Adjacent
            # text nodes can form a link even when neither is a link by itself.
            escaped = re.sub(r"\\.|[\[\]]", lambda m: m[0] if m[0].startswith("\\") else "\\" + m[0], escaped)
            if escaped != node.content:
                node = replace(node, content=escaped)
        result.append(node)
    return tuple(result)


def tokens(nodes: Sequence[Node]) -> list[Token]:
    result: list[Token] = []
    for node in nodes:
        if node.kind == "sequence":
            result.extend(tokens(node.children))
            continue
        container = node.kind in {
            "strong",
            "em",
            "u",
            "subtext",
            "spoiler",
            "s",
            "link",
            "paragraph",
            "heading",
            "blockquote",
            "bullet_list",
            "ordered_list",
            "list_item",
            "table",
            "thead",
            "tbody",
            "tr",
            "th",
            "td",
        }
        token = Token(node.kind + ("_open" if container else ""), node.tag, 1 if container else 0)
        token.content = node.content
        token.attrs = dict(node.attrs)
        token.markup = node.markup
        token.info = node.info
        token.block = node.block
        token.hidden = node.hidden
        if "start" in token.attrs:
            # mdformat counts from an ordered list's first number.
            token.attrs["start"] = int(token.attrs["start"])
        if node.kind in {"inline", "image"}:
            token.children = tokens(node.children)
        result.append(token)
        if container:
            result.extend(tokens(node.children))
            result.append(Token(node.kind + "_close", node.tag, -1))
    return result


def markdown(nodes: Sequence[Node], *, discord: bool = False, escape: Callable[[str], str] | None = None) -> str:
    # The callback can be stateful or own a mounted view. Cache its output,
    # never the callable or its owner.
    return _markdown(_destination_nodes(nodes, discord, escape), escape is not None)


@lru_cache(maxsize=2048)
def _markdown(nodes: tuple[Node, ...], escaped: bool) -> str:
    """Serialize a composed tree without interpreting literal nodes as markup."""

    def flatten(items: Sequence[Node]) -> list[Node]:
        return [child for item in items for child in (flatten(item.children) if item.kind == "sequence" else [item])]

    stream: list[Token] = []
    pending: list[Node] = []

    def flush() -> None:
        if pending:
            inline = Token("inline", "", 0)
            inline.children = tokens(pending)
            stream.extend([Token("paragraph_open", "p", 1), inline, Token("paragraph_close", "p", -1)])
            pending.clear()

    for node in flatten(nodes):
        if node.block:
            flush()
            stream.extend(tokens((node,)))
        else:
            pending.append(node)
    flush()
    # mdformat rewrites leading spaces and trailing newlines even in html_inline
    # tokens. Restore Discord markup after serialization so copied messages survive
    # unchanged, including when nested inside authored formatting.
    prefix = "squidRawSlot"
    while prefix in repr(nodes):
        prefix += "X"
    raw: dict[str, str] = {}
    subtext_line, subtext_end = prefix + "SubtextLine", prefix + "SubtextEnd"

    def protect_raw(items: Sequence[Token]) -> None:
        for token in items:
            if token.type == "html_inline":
                marker = f"{prefix}{len(raw)}End"
                raw[marker] = token.content
                token.content = marker
            if token.type == "link_open" and isinstance(title := token.attrs.get("title"), str):
                # mdformat escapes the quotes in titles, but Markdown also
                # consumes backslash escapes and character references.
                token.attrs["title"] = title.replace("\\", "\\\\").replace("&", "&amp;")
            if token.children:
                protect_raw(token.children)

    def render_children(node: RenderTreeNode, context: RenderContext) -> str:
        return "".join(child.render(context) for child in node.children)

    def render_style(node: RenderTreeNode, context: RenderContext) -> str:
        content = render_children(node, context)
        body = content.strip()
        if not body:
            return content
        # A captured value can put whitespace next to a delimiter, which
        # turns emphasis markers into visible punctuation.
        left, _, right = content.partition(body)
        mark = "~~" if node.type == "s" else node.markup
        return f"{left}{mark}{body}{mark}{right}"

    def render_subtext(node: RenderTreeNode, context: RenderContext) -> str:
        lines = render_children(node, context).split("\n")
        return "\n".join(subtext_line + line if line.strip() else line for line in lines) + subtext_end

    def render_literal(node: RenderTreeNode, context: RenderContext) -> str:
        return node.content

    protect_raw(stream)
    # Our parser enables strikethrough and tables. The full GFM plugin
    # treats an ordinary link labelled [x] as a task-list checkbox.
    renderers: dict[str, Callable[[RenderTreeNode, RenderContext], str]] = {
        **dict.fromkeys(("em", "strong", "u", "s", "spoiler"), render_style),
        "subtext": render_subtext,
    }
    if escaped:
        renderers.update(text=render_literal, paragraph=render_children)
    plugin = SimpleNamespace(
        RENDERERS=renderers, POSTPROCESSORS={"text": PARSER_EXTENSIONS["gfm"].POSTPROCESSORS["text"]}
    )
    plugins = [plugin, PARSER_EXTENSIONS["tables"]]
    rendered = MDRenderer().render(stream, {"parser_extension": plugins}, {}, finalize=False)
    if subtext_end in rendered:
        # Discord subtext marks a whole line, so give subtext lines of their own.
        rendered = re.sub(f"[ \t]*(\n?){subtext_line}", lambda m: "\n-# " if m.start() or m[1] else "-# ", rendered)
        rendered = re.sub(f"{subtext_end}[ \t]*+(?!\n|$)", "\n", rendered)
        rendered = re.sub(f"{subtext_end}[ \t]*", "", rendered)
    if raw:
        return re.sub("|".join(map(re.escape, raw)), lambda match: raw[match[0]], rendered)
    return rendered


def formatted(node: Node) -> bool:
    return any(formatted(child) for child in node.children) if node.kind == "sequence" else node.kind != "text"
