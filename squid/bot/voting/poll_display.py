"""Poll content shared by the wizard preview and published polls."""

from collections.abc import Iterable, Mapping

import squid_ui as sl


def poll_question(question: str) -> sl.semantic.Heading:
    return sl.heading(sl.plain(question))


def poll_choices(options: Iterable[tuple[str, str, str]], details: Mapping[str, sl.TextLike] = {}) -> sl.semantic.List:
    """List choices in order from their keys, labels, and optional emojis.

    *details*, keyed like the options, follows a choice's label, such as its tally.
    """
    items = []
    for key, label, emoji in options:
        choice = sl.md(t"{sl.emoji_text(emoji)} {label}") if emoji else sl.plain(label)
        if (detail := details.get(key)) is not None:
            choice = sl.md(t"{choice} — {detail}")
        items.append(sl.bullet(choice, key=key))
    return sl.bullets(*items, key="poll.options")
