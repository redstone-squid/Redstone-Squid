"""Text vocabulary shared with the independent squid-i18n package."""

from squid_i18n import (
    NEUTRAL,
    Localization,
    Markup,
    Text,
    TextLike,
    TextValue,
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
    resolve_text,
    source_text,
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


__all__ = [
    "NEUTRAL",
    "Localization",
    "Markup",
    "Text",
    "TextLike",
    "TextValue",
    "capture_label",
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
    "resolve_text",
    "source_text",
    "strong",
    "subtext",
    "text_link",
    "timestamp_text",
    "tr",
    "underline",
]
