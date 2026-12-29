"""Lower resolved text structure into Slack text."""

import re
from collections.abc import Iterator, Sequence
from dataclasses import replace
from html import escape

from squid_i18n import tree
from squid_ui.content.assets import http_url
from squid_ui.content.emoji import emoji_label
from squid_ui.content.text import fit_labels
from squid_ui.ext.slack import scene
from squid_ui.ext.slack.limits import SlackComponentLimits
from squid_ui.planning.controls import Option

_LITERAL = frozenset(
    {
        "text",
        "source",
        "escape",
        "linebreak",
        "mention",
        "emoji",
        "discord_markup",
        "timestamp",
        "softbreak",
        "hardbreak",
    }
)
_EMOJI_CODE = re.compile(r":[a-z0-9_+'-]+:")
_UNSTYLED = scene.SlackSpan("")
_STYLES = {
    "strong": replace(_UNSTYLED, bold=True),
    "em": replace(_UNSTYLED, italic=True),
    "u": replace(_UNSTYLED, underline=True),
    "s": replace(_UNSTYLED, strike=True),
}


def menu_options(options: tuple[Option, ...], limits: SlackComponentLimits) -> tuple[scene.SlackOption, ...]:
    labels = fit_labels((option.label for option in options), limits.option_label)
    descriptions = fit_labels((option.description or "" for option in options), limits.option_description)
    return tuple(
        scene.SlackOption(
            scene.SlackText(
                emoji_label(label, option.emoji, limit=limits.option_label),
                scene.SlackTextKind.PLAIN,
                emoji=False,
                verbatim=None,
            ),
            option.value,
            scene.SlackText(description, scene.SlackTextKind.PLAIN, emoji=False, verbatim=None)
            if option.description is not None
            else None,
        )
        for option, label, description in zip(options, labels, descriptions, strict=True)
    )


def spans(nodes: Sequence[tree.Node]) -> tuple[scene.SlackSpan, ...] | None:
    """Split text wherever its style or link changes.

    Return None for text Slack cannot show inside one block, such as a list or a
    spoiler, which it has no way to hide.
    """
    runs: list[tuple[scene.SlackSpan, list[str]]] = []

    def visit(node: tree.Node, style: scene.SlackSpan) -> bool:
        if node.kind in _LITERAL or node.kind in ("code_inline", "command"):
            content = tree.plain(node)
            if node.kind not in _LITERAL:
                style = replace(style, code=True)
            if runs and runs[-1][0] == style:
                runs[-1][1].append(content)
            elif content:
                runs.append((style, [content]))
            return True
        if added := _STYLES.get(node.kind):
            style = replace(
                style,
                bold=style.bold or added.bold,
                italic=style.italic or added.italic,
                underline=style.underline or added.underline,
                strike=style.strike or added.strike,
            )
        elif node.kind == "link":
            attrs = dict(node.attrs)
            style = replace(style, url=attrs["href"])
            if not tree.plain(node).strip():
                # Slack drops an empty link, and nobody can see a blank one.
                return visit(tree.literal((attrs.get("title") or "").strip() or attrs["href"]), style)
        elif node.kind not in ("sequence", "subtext"):
            return False
        return all(visit(child, style) for child in node.children)

    if not all(visit(node, _UNSTYLED) for node in nodes):
        return None
    return tuple(replace(style, content="".join(content)) for style, content in runs)


def unstyled(value: Sequence[scene.SlackSpan]) -> str | None:
    """The text, or None if showing it plainly would lose a style or link."""
    if len(value) > 1 or any(replace(span, content="") != _UNSTYLED for span in value):
        return None
    return value[0].content if value else ""


def mrkdwn(value: Sequence[scene.SlackSpan]) -> str | None:
    """Encode text for a block that takes only mrkdwn.

    mrkdwn cannot escape its own markers or emoji codes such as :door:, and ignores
    markers inside a word, beside a space or across lines. Return None when the reader would see different text.
    """
    parts: list[str] = []
    for index, span in enumerate(value):
        content = escape(span.content, quote=False)
        if span.underline or any(marker in content for marker in ("`" if span.code else "*_~`")):
            return None
        if not span.code and _EMOJI_CODE.search(content):
            return None
        marks = "*" * span.bold + "_" * span.italic + "~" * span.strike + "`" * span.code
        if marks:
            before = value[index - 1].content[-1:] if index else ""
            after = value[index + 1].content[:1] if index + 1 < len(value) else ""
            if span.content != span.content.strip() or "\n" in span.content or before.isalnum() or after.isalnum():
                return None
        if span.url is not None:
            # Slack reads other destinations, such as !here or @U123, as notifications.
            if http_url(span.url) is None or any(char in span.url for char in "|<>"):
                return None
            content = f"<{escape(span.url, quote=False)}|{content}>"
        parts.append(marks + content + marks[::-1])
    return "".join(parts)


def notification(value: Sequence[scene.SlackSpan]) -> str:
    """Encode text for a message's fallback, keeping links and local times but no styling."""

    def parts() -> Iterator[str]:
        for span in value:
            content = escape(span.content, quote=False)
            if span.date is not None:
                yield f"<!date^{span.date.timestamp}^{span.date.format}|{content}>"
            elif span.url is not None:
                yield f"<{escape(span.url, quote=False).replace('|', '%7C')}|{content}>"
            else:
                yield content

    return "".join(parts())
