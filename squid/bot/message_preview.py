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
) -> tuple[ui.LayoutNode[ComponentsV2Target, Request], ...]:
    """Compose a preview from source details the destination is allowed to show."""
    children: list[ui.LayoutNode[ComponentsV2Target, Request]] = []
    if author is not None or content is not None:
        body = Text.join("\n", (part for part in (author, content) if part is not None))
        body_node = ui.paragraph(body).truncate()
        children.append(ui.cluster(body_node, ui.figure(avatar_url)).unbreakable() if avatar_url else body_node)
    if reply is not None:
        children.append(ui.paragraph(reply).truncate())
    if media:
        children.append(ui.media(*media[:10], key="preview-attachments", display=ui.semantic.MediaDisplay.COLLECTION))
    if jump_url is not None:
        children.append(ui.action_row(ui.link(jump_label, jump_url, key="preview-jump")))
    return tuple(children)
