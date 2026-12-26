"""Portable emoji metadata shared by forms, primitives, scenes, and renderers."""

from dataclasses import dataclass

__all__ = ["Emoji", "EmojiLike", "emoji_label", "normalize_emoji"]


@dataclass(frozen=True, slots=True)
class Emoji:
    """A Unicode or Discord custom emoji."""

    name: str
    id: int | None = None
    animated: bool = False

    def __post_init__(self) -> None:
        if not self.name:
            message = "Emoji name must not be empty"
            raise ValueError(message)
        if self.id is not None and self.id <= 0:
            message = "Emoji id must be positive"
            raise ValueError(message)
        if self.id is None and self.animated:
            message = "Unicode emoji cannot be animated"
            raise ValueError(message)

    @property
    def plain(self) -> str:
        """Use a shortcode where a Discord custom emoji cannot be displayed."""
        return self.name if self.id is None else f":{self.name}:"


type EmojiLike = str | Emoji


def normalize_emoji(value: EmojiLike | None) -> Emoji | None:
    """Normalize shorthand Unicode emoji to the public metadata value."""
    return Emoji(value) if isinstance(value, str) else value


def emoji_label(label: str, emoji: EmojiLike | None, *, limit: int | None = None) -> str:
    """Include the emoji on text-only controls when it fits beside the full label."""
    if emoji is None:
        return label
    symbol = emoji.plain if isinstance(emoji, Emoji) else emoji
    caption = f"{symbol} {label}" if label.strip() else symbol
    return label if limit is not None and len(caption) > limit else caption
