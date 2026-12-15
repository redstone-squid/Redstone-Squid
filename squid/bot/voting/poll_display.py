"""Poll content shared by the wizard preview and published polls."""

from collections.abc import Iterable, Mapping

import squid_ui as ui


def poll_question(question: str) -> ui.semantic.Heading:
    return ui.heading(ui.plain(question))


def poll_choices(options: Iterable[tuple[str, str, str]], details: Mapping[str, ui.TextLike] = {}) -> ui.semantic.List:
    """List choices in order from their keys, labels, and optional emojis.

    *details*, keyed like the options, follows a choice's label, such as its tally.
    """
    items = []
    for key, label, emoji in options:
        choice = ui.md(t"{ui.emoji_text(emoji)} {label}") if emoji else ui.plain(label)
        if (detail := details.get(key)) is not None:
            choice = ui.md(t"{choice} — {detail}")
        items.append(ui.bullet(choice, key=key))
    return ui.bullets(*items, key="poll.options")
