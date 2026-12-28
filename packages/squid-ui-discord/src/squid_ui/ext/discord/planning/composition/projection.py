"""Project text and controls into Discord scene values."""

from collections.abc import Callable, Iterator, Sequence

import discord
from squid_i18n import TextBackground, TextColor, tree
from squid_i18n.text import unix_seconds
from squid_ui.content.text import fit_labels, trim
from squid_ui.ext.discord import scene
from squid_ui.ext.discord.limits import ComponentLimits
from squid_ui.planning import controls
from squid_ui.planning.composition import PlanningContext
from squid_ui.planning.realizations import (
    ControlRealization,
    TextRealization,
    TextSequenceRealization,
    TimeRealization,
)
from squid_ui.routing import RouteRef


def escape_text(value: str) -> str:
    """Use discord.py for Markdown escaping; channel references also stay literal."""
    return discord.utils.escape_markdown(discord.utils.escape_mentions(value), ignore_links=False).replace(
        "<#", "<\u200b#"
    )


_COLOR_CODES = {color: 30 + index for index, color in enumerate(TextColor)}
_BACKGROUND_CODES = {color: 40 + index for index, color in enumerate(TextBackground)}
_ANSI_RESET = "\x1b[0m"
ANSI_FENCE_CHARS = len("```ansi\n\n```")


def _ansi_opening(style: tree.CodeStyle) -> str:
    codes = (
        1 if style.strong else None,
        4 if style.underline else None,
        _BACKGROUND_CODES[TextBackground(style.background)] if style.background else None,
        _COLOR_CODES[TextColor(style.color)] if style.color else None,
    )
    return "".join(f"\x1b[{code}m" for code in codes if code is not None)


def _ansi_code(nodes: Sequence[tree.Node]) -> str:
    parts: list[str] = []
    for text, style in tree.code_runs(nodes):
        # An escape character in the content could restyle the rest of the block.
        text = text.replace("\x1b", "")
        opening = _ansi_opening(style)
        parts.append(f"{opening}{text}{_ANSI_RESET}" if opening else text)
    return "".join(parts)


def ansi_offsets(nodes: Sequence[tree.Node], offsets: Sequence[int]) -> tuple[int, ...]:
    """Convert offsets in the visible text to offsets that also count colour codes.

    A page that starts inside a coloured run repeats its codes, which this leaves out.
    """
    result: list[int] = []
    visible = codes = 0
    remaining = iter(offsets)
    offset = next(remaining, None)
    for text, style in tree.code_runs(nodes):
        opening = _ansi_opening(style)
        while offset is not None and offset <= visible:
            result.append(offset + codes)
            offset = next(remaining, None)
        visible += len(text)
        codes += len(opening) + len(_ANSI_RESET) if opening else 0
    while offset is not None:
        result.append(offset + codes)
        offset = next(remaining, None)
    return tuple(result)


def discord_text(payload: TextRealization, escape: Callable[[str], str] | None = None) -> str:
    if isinstance(payload, TimeRealization):
        prefix = discord_time_prefix(payload, escape)
        if payload.timezone is not None:
            return prefix + payload.display
        return prefix + f"<t:{unix_seconds(payload.instant)}:{payload.style}>"
    if payload.shortening is not None and not payload.visible_nodes:
        return ""
    if payload.role == "code" and payload.colored:
        return f"```ansi\n{_ansi_code(payload.visible_nodes).replace('```', '``\u200b`')}\n```"
    if payload.role == "code":
        content = "".join(tree.plain(node) for node in payload.visible_nodes).replace("```", "``\u200b`")
        return f"```{payload.language}\n{content}\n```"
    content = tree.markdown(payload.visible_nodes, discord=True, escape=escape)
    if payload.role == "heading":
        return "#" * payload.level + " " + content
    if payload.role == "note":
        # Discord subtext covers one line, so mark each line. A marker alone would print.
        return "\n".join("-# " + line if line.strip() else line for line in content.splitlines())
    if payload.role == "quote":
        return "\n".join("> " + line for line in content.splitlines())
    return content


def candidate_text(payload: TextRealization, context: PlanningContext) -> str:
    """Draw a payload once per plan, since most candidates differ in only a few of their texts."""
    drawn = context.drawn_text.get(id(payload))
    if drawn is None:
        drawn = context.drawn_text[id(payload)] = payload, discord_text(payload, context.escape_text)
    return drawn[1]


def discord_rows(sequence: TextSequenceRealization, escape: Callable[[str], str] | None) -> Iterator[str]:
    """Project list rows with their markers, merging any continuations on this page."""
    for item in sequence.display_items:
        yield item.prefix + (
            "".join(tree.plain(node) for node in item.nodes)
            if sequence.literal
            else tree.markdown(item.nodes, discord=True, escape=escape)
        )


def discord_sequence(sequence: TextSequenceRealization, escape: Callable[[str], str] | None = None) -> str:
    rendered = sequence.prefix + sequence.separator.join(discord_rows(sequence, escape)) + sequence.suffix
    if sequence.notice:
        rendered += ("\n" if rendered else "") + tree.markdown(sequence.notice, discord=True, escape=escape)
    return rendered


def discord_time_prefix(payload: TimeRealization, escape: Callable[[str], str] | None = None) -> str:
    if payload.native_prefix is not None:
        return payload.native_prefix
    # Serialize the label separately so a trailing space cannot become an HTML entity.
    return tree.markdown(payload.prefix[:-1], discord=True, escape=escape) + " " if payload.prefix else ""


def resolve_select(
    node: controls.Select | controls.EntitySelect, limits: ComponentLimits
) -> scene.Select | scene.RoutedSelect | scene.EntitySelect:
    """Draw a portable resolved choice using Discord's scene vocabulary, cutting text a menu cannot hold.

    Option values are identifiers, so an oversized one is left for the limit checks to reject.
    """
    placeholder = None if node.placeholder is None else trim(node.placeholder, limits.select_placeholder)
    if isinstance(node, controls.EntitySelect):
        return scene.EntitySelect(
            node.entity_type,
            node.action,
            placeholder,
            node.default_values,
            node.conversation_types,
            node.min_values,
            node.max_values,
            node.disabled,
            node.mode,
        )
    labels = fit_labels((item.label for item in node.options), limits.option_label)
    descriptions = fit_labels((item.description or "" for item in node.options), limits.option_description)
    options = tuple(
        scene.Option(
            label,
            item.value,
            None if item.description is None else description,
            item.default,
            item.emoji,
        )
        for item, label, description in zip(node.options, labels, descriptions, strict=True)
    )
    match node.destination:
        case RouteRef(route_id):
            return scene.RoutedSelect(options, route_id, placeholder, node.min_values, node.max_values, node.disabled)
        case controls.Action(key, mode):
            return scene.Select(options, key, placeholder, node.min_values, node.max_values, node.disabled, mode)


def resolve_button(control: ControlRealization) -> scene.Button | scene.RoutedButton | scene.Link:
    """Draw a portable resolved button using Discord's scene vocabulary."""
    match control.destination:
        case controls.Action(key, mode):
            return scene.Button(
                control.label, key, control.style, emoji=control.emoji, disabled=control.disabled, mode=mode
            )
        case RouteRef(route_id):
            return scene.RoutedButton(
                control.label, route_id, control.style, emoji=control.emoji, disabled=control.disabled
            )
        case controls.Url(url):
            return scene.Link(control.label or None, url, emoji=control.emoji, disabled=control.disabled)
