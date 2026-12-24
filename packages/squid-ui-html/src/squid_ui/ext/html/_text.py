"""Lower resolved text structure into the HTML scene's existing safe elements."""

from collections.abc import Iterator
from dataclasses import replace

from squid_i18n import tree
from squid_ui.ext.html import scene


def html_text(nodes: tuple[tree.Node, ...], *, in_link: bool = False) -> scene.HtmlNode:
    children = tuple(child for node in nodes for child in _html_nodes(node, in_link=in_link))
    if len(children) == 1:
        return children[0]
    return scene.HtmlElement(scene.HtmlTag.DIV if has_blocks(nodes) else scene.HtmlTag.SPAN, children)


def has_blocks(nodes: tuple[tree.Node, ...]) -> bool:
    """Whether text holds paragraphs, lists or other elements HTML forbids inside a paragraph."""
    return any(node.block or has_blocks(node.children) for node in nodes)


def html_code(nodes: tuple[tree.Node, ...]) -> tuple[scene.HtmlNode, ...]:
    """Draw a coloured code block's text. The document's CSS defines the colour classes."""
    result: list[scene.HtmlNode] = []
    for text, style in tree.code_runs(nodes):
        node: scene.HtmlNode = scene.HtmlText(text)
        if style.underline:
            node = scene.HtmlElement(scene.HtmlTag.U, (node,))
        if style.strong:
            node = scene.HtmlElement(scene.HtmlTag.STRONG, (node,))
        classes = [
            f"squid-{kind}-{value}" for kind, value in (("text", style.color), ("bg", style.background)) if value
        ]
        if classes:
            attribute = scene.HtmlAttribute(scene.HtmlAttributeName.CLASS, " ".join(classes))
            node = scene.HtmlElement(scene.HtmlTag.SPAN, (node,), attributes=(attribute,))
        result.append(node)
    return tuple(result)


def _html_nodes(node: tree.Node, *, in_link: bool, fallback: Iterator[str] | None = None) -> tuple[scene.HtmlNode, ...]:
    if node.kind == "image" or (node.kind == "link" and not in_link):
        attrs = dict(node.attrs)
        title = attrs.get("title")
        attributes: tuple[scene.HtmlAttribute, ...] = (
            () if title is None else (scene.HtmlAttribute(scene.HtmlAttributeName.TITLE, title),)
        )
        if node.kind == "image":
            alt = tree.plain(node) if fallback is None else next(fallback, "")
            attributes += (scene.HtmlAttribute(scene.HtmlAttributeName.ALT, alt),)
            return (scene.HtmlElement(scene.HtmlTag.IMG, attributes=attributes, url=scene.HtmlUrlRef(attrs["src"])),)

        href = attrs["href"]
        if not tree.plain(node).strip():
            # Name the first image, even through nested styling. Its alt text
            # keeps the link visible when the browser cannot load the image.
            fallback = iter(((title or "").strip() or href,))
        label = tuple(child for item in node.children for child in _html_nodes(item, in_link=True, fallback=fallback))
        if fallback is not None and (caption := next(fallback, None)) is not None:
            label = (scene.HtmlText(caption),)
        return (scene.HtmlElement(scene.HtmlTag.A, label, attributes=attributes, url=scene.HtmlUrlRef(href)),)

    children = tuple(child for item in node.children for child in _html_nodes(item, in_link=in_link, fallback=fallback))
    match node.kind:
        case "inline" | "sequence" | "link":
            # A nested anchor would close the enclosing link in the browser.
            return children
        case "text" if "\n" in node.content:
            # HTML shows a bare newline as a space. Keep it after the <br>, where it is
            # invisible, so character budgets still count it.
            first, *rest = node.content.split("\n")
            lines = (
                part for line in rest for part in (scene.HtmlElement(scene.HtmlTag.BR), scene.HtmlText("\n" + line))
            )
            return (scene.HtmlText(first), *lines)
        case "text" | "mention" | "emoji" | "discord_markup" | "timestamp":
            return (scene.HtmlText(tree.plain(node)),)
        case "softbreak":
            return (scene.HtmlText("\n"),)
        case "hardbreak":
            return (scene.HtmlElement(scene.HtmlTag.BR, ()),)
        case "command":
            return (scene.HtmlElement(scene.HtmlTag.CODE, (scene.HtmlText(tree.plain(node)),)),)
        case "code_inline":
            return (scene.HtmlElement(scene.HtmlTag.CODE, (scene.HtmlText(node.content),)),)
        case "fence" | "code_block":
            return (
                scene.HtmlElement(
                    scene.HtmlTag.PRE, (scene.HtmlElement(scene.HtmlTag.CODE, (scene.HtmlText(node.content),)),)
                ),
            )
        case _:
            try:
                tag = scene.HtmlTag(node.tag)
            except ValueError:
                return children or (scene.HtmlText(node.content),)
            if node.hidden:
                return children
            if node.kind == "ordered_list" and (start := dict(node.attrs).get("start")):
                # Browsers number the remaining items from the first one's value.
                first, *rest = children
                assert isinstance(first, scene.HtmlElement)
                value = scene.HtmlAttribute(scene.HtmlAttributeName.VALUE, int(start))
                children = (replace(first, attributes=(value,)), *rest)
            return (scene.HtmlElement(tag, children),)
