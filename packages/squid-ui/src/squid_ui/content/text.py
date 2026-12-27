"""Text vocabulary shared with the independent squid-i18n package."""

from squid_i18n import (
    NEUTRAL,
    InlineStyle,
    Localization,
    Markup,
    Text,
    TextBackground,
    TextColor,
    TextLike,
    TextValue,
    colored,
    command_mention,
    current_localization,
    discord_markup,
    discord_text,
    emoji_text,
    emphasis,
    inline_code,
    localization_scope,
    md,
    md_tr,
    mention,
    plain,
    restyle,
    source_text,
    spoiler,
    strikethrough,
    strong,
    subtext,
    text_link,
    timestamp_text,
    tr,
    underline,
)


def capture_label(value: TextLike) -> str | Text:
    """Snapshot a label for later display, preserving plain strings and deferred translations."""
    return str.__str__(value) if isinstance(value, str) else Text(value)


def trim(text: str, limit: int) -> str:
    """Trim to at most ``limit`` characters, marking any cut with a trailing ellipsis."""
    if len(text) <= limit:
        return text
    if limit <= 1:
        return "\N{HORIZONTAL ELLIPSIS}" if limit == 1 else ""
    return text[: limit - 1].rstrip() + "\N{HORIZONTAL ELLIPSIS}"


__all__ = [
    "NEUTRAL",
    "InlineStyle",
    "Localization",
    "Markup",
    "Text",
    "TextBackground",
    "TextColor",
    "TextLike",
    "TextValue",
    "capture_label",
    "colored",
    "command_mention",
    "current_localization",
    "discord_markup",
    "discord_text",
    "emoji_text",
    "emphasis",
    "inline_code",
    "localization_scope",
    "md",
    "md_tr",
    "mention",
    "plain",
    "restyle",
    "source_text",
    "spoiler",
    "strikethrough",
    "strong",
    "subtext",
    "text_link",
    "timestamp_text",
    "tr",
    "trim",
    "underline",
]
