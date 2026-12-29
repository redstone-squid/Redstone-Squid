"""Provide the bot's translated chrome, colour palette, and reusable layout helpers.

Chrome is the shared text for controls and notices, such as Close and Loading.
The node helpers build composable layout descriptions; render_payload turns a
complete description into a Discord message payload. The squid-ui packages plan
the layout and handle delivery, using the caller's render-time localization.
"""

from collections.abc import Sequence

import squid_ui as ui
import squid_ui.ext.discord as sd
from squid.bot.chrome import CHROME
from squid.core.catalogue.domain.baseline import display_baseline
from squid.core.i18n import tr
from squid_i18n import Text, current_localization
from squid_ui.ext.discord import MessageRootDefaults, Request
from squid_ui.ext.discord.target_types import ComponentsV2Target
from squid_ui.planning.resources import EMPTY_COST, ResourceCost

__all__ = [
    "CHROME",
    "HOST_DEFAULTS",
    "card_node",
    "error_node",
    "render_payload",
    "text_node",
    "tr",
    "truncate_display_text",
    "user_inline_text",
    "user_markdown",
    "user_markdown_paragraph",
]

HOST_DEFAULTS = MessageRootDefaults(
    chrome=CHROME,
    palette=ui.Palette(
        brand=0x5865F2,
        neutral=0x4F545C,
        info=0x5865F2,
        success=0x43B581,
        warning=0xFAA61A,
        danger=0xF04747,
    ),
    presentation_variables=(display_baseline,),
)
"""Shared chrome and palette defaults. `sd.install` supplies runtime services and challenge handling."""


def render_payload(
    nodes: ui.DocumentLike[ComponentsV2Target, Request],
    *,
    localization: ui.text.Localization | None = None,
    strict: bool = False,
    composition: ui.planning.CompositionOptions | None = None,
    reservation: ResourceCost = EMPTY_COST,
) -> sd.messages.payload.MessagePayload:
    """Render a complete Discord payload in the bot's chrome, in the enclosing localization scope by default."""
    return sd.rendering.render_static(
        nodes,
        chrome=CHROME,
        localization=localization or current_localization(),
        palette=HOST_DEFAULTS.palette,
        strict=strict,
        composition=composition,
        reservation=reservation,
    )


def user_inline_text(content: str) -> Text:
    """Render user text literally on a single line."""
    return ui.plain(" ".join(content.split()))


def user_markdown(content: str) -> Text:
    """Read user Markdown, or show it literally if it has unsupported syntax such as pasted Discord subtext."""
    text = ui.md(content)
    try:
        # Markdown normally parses during layout, too late to recover just this text.
        text.document(current_localization())
    except ValueError:
        return ui.plain(content)
    return text


def user_markdown_paragraph(content: str) -> ui.LayoutNode[ComponentsV2Target, Request]:
    """Render `user_markdown` in its own Discord text component, or an excerpt when it does not fit."""
    # Finding an exact fit beside a card's other fields can stall the bot for seconds.
    excerpts = (truncate_display_text(content, limit) for limit in (2000, 500, 100) if len(content) > limit)
    primary, *alternates = (ui.paragraph(user_markdown(excerpt)) for excerpt in (content, *excerpts))
    return ui.fallback(primary, *alternates) if alternates else primary


def truncate_display_text(content: str, limit: int) -> str:
    """Fit text into a Discord display budget with an explicit marker."""
    if len(content) <= limit:
        return content
    if limit <= 1:
        return "\u2026"[:limit]
    return content[: limit - 1].rstrip() + "\u2026"


def card_node(
    title: ui.TextLike,
    description: ui.TextLike | None = None,
    *,
    accent_colour: ui.Accent = ui.Tone.SUCCESS,
    fields: Sequence[ui.semantic.Field] = (),
    footer: ui.TextLike | None = None,
    media: Sequence[str] = (),
) -> ui.LayoutNode[ComponentsV2Target, Request]:
    """Build a semantic card that can be composed inside a component render."""
    extra_media = media[1:]
    return ui.section(
        # Shorten the description before reducing fields or the footer.
        description and ui.paragraph(description).truncate(),
        bool(fields) and ui.fields(*fields),
        bool(extra_media) and ui.media(*extra_media, key="media"),
        footer and ui.note(footer),
        title=ui.heading(title),
        accent=accent_colour,
        thumbnail=media[0] if media else None,
    )


def text_node(content: ui.TextLike, *, accent_colour: ui.Accent = None) -> ui.LayoutNode[ComponentsV2Target, Request]:
    """Build a truncating text response for composition inside a component render."""
    # Truncate-wrapped rather than bare: a plain paragraph lowers to Never, which *raises*
    # on an overlong message. This is the bot's most-used reply path, so it clips.
    node: ui.LayoutNode[ComponentsV2Target, Request] = ui.paragraph(content).truncate()
    if accent_colour is not None:
        node = ui.section(node, accent=accent_colour)
    return node


def error_node(title: ui.TextLike, description: ui.TextLike | None) -> ui.LayoutNode[ComponentsV2Target, Request]:
    """Build an error card for composition inside a component render."""
    return card_node(
        title,
        Text(t":x: {description or ''}"),
        accent_colour=ui.Tone.DANGER,
    )
