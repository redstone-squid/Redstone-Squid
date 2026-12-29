"""Composable Discord source-message previews."""

from collections.abc import Sequence

import squid_ui as ui
from squid_i18n import Text
from squid_ui.ext.discord import Request
from squid_ui.ext.discord.target_types import ComponentsV2Target


def message_preview(
    *,
    content: ui.TextLike | None = None,
    author: ui.TextLike | None = None,
    avatar_url: str | None = None,
    reply: ui.TextLike | None = None,
    media: Sequence[str] = (),
    jump_url: str | None = None,
    jump_label: ui.TextLike = "Original Discord message",
) -> tuple[ui.Conditional[ui.LayoutNode[ComponentsV2Target, Request]], ...]:
    """Compose a preview from source details the destination is allowed to show."""
    body = ui.paragraph(Text.join("\n", (part for part in (author, content) if part is not None))).truncate()
    return (
        (author is not None or content is not None)
        and (ui.cluster(body, ui.figure(avatar_url)).unbreakable() if avatar_url else body),
        reply is not None and ui.note(reply).truncate(),
        bool(media) and ui.media(*media[:10], display=ui.semantic.MediaDisplay.COLLECTION),
        jump_url is not None and ui.action_row(ui.link(jump_label, jump_url)),
    )
