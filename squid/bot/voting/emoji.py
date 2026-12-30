"""Checks on the emojis that voting cards show."""

import discord


def emoji_is_usable(client: discord.Client, emoji: str) -> bool:
    """Whether the bot has access to the emoji, including from another server."""
    parsed = discord.PartialEmoji.from_str(emoji)
    if not parsed.is_custom_emoji():
        return True
    custom = client.get_emoji(parsed.id or 0)
    return custom is not None and custom.is_usable()
