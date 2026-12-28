"""Text vocabulary shared with the independent squid-i18n package."""

from collections.abc import Iterable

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


def fit_labels(values: Iterable[str], limit: int) -> tuple[str, ...]:
    """Shorten a menu together so shared prefixes don't hide the difference."""
    labels = tuple(values)
    fitted = [trim(label, limit) for label in labels]
    if limit < 3 or len(set(fitted)) == len(labels):
        return tuple(fitted)

    groups: dict[str, list[int]] = {}
    for index, caption in enumerate(fitted):
        groups.setdefault(caption, []).append(index)
    for indices in groups.values():
        if len(indices) < 2:
            continue
        originals = [labels[i] for i in indices]
        if len(set(originals)) == 1:
            continue
        # Prefer the start and end together for filenames and version suffixes.
        tail = limit // 2
        for i in indices:
            if len(labels[i]) > limit:
                fitted[i] = labels[i][: limit - tail - 1].rstrip() + "…" + labels[i][-tail:].lstrip()
        if len({fitted[i] for i in indices}) < len(set(originals)):
            # A long shared suffix can hide the difference too. Start just
            # before the first differing character and keep as much as fits.
            first, last = min(originals), max(originals)
            difference = next((i for i, char in enumerate(first) if char != last[i]), len(first))
            start = max(0, difference - limit // 4)
            for i in indices:
                if len(labels[i]) > limit:
                    fitted[i] = "…" + trim(labels[i][start:], limit - 1)
    return tuple(fitted)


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
    "fit_labels",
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
