"""Components V2 starboard rendering."""

import discord

import squid_ui as ui
import squid_ui.ext.discord as sd
from squid.bot.i18n import localization_for
from squid.bot.message_preview import message_preview
from squid.bot.ui import render_payload
from squid.core.i18n import tr
from squid.core.starboard.application import EntryState
from squid.core.starboard.models import StarboardConfig
from squid_i18n import NUMBER, Text, discord_markup, emoji_text, md, md_tr, mention
from squid_ui.ext.discord import Request
from squid_ui.ext.discord.target_types import ComponentsV2Target


def starboard_layout(
    state: EntryState, message: discord.Message, *, locale: str | None = None
) -> sd.messages.payload.MessagePayload:
    """Render the post for one starboard entry."""
    card = starred_message(state.config, message, score=state.entry.score, raw_count=state.entry.raw_count)
    return render_payload([card], localization=localization_for(locale))


def starred_message(
    config: StarboardConfig, message: discord.Message, *, score: float, raw_count: int
) -> ui.LayoutNode[ComponentsV2Target, Request]:
    """Show a source message with its score, in the board's style."""
    author_name = getattr(message.author, "display_name", message.author.name)
    avatar_url = message.author.display_avatar.url
    heading = md(t"**{author_name}**")
    if config.ping_author:
        heading = md(t"{mention(message.author.id)} · **{author_name}**")
    media = tuple(attachment.url for attachment in message.attachments[:10]) if config.attachments_list else ()
    # The source message is already Discord markup, so it is copied as written.
    content = discord_markup(message.content) or None
    if content is None and not media:
        content = md_tr(t"bot-starboard-render-no-text-content = *(no text content)*")
    reply = None
    reference = message.reference
    # A forwarded message has a reference too, but it replies to nothing.
    if config.replied_to and reference is not None and reference.type is discord.MessageReferenceType.reply:
        reply_url = reference.jump_url
        reply = md_tr(t"starboard-post-reply = Replying to [a message]({reply_url})")
    preview = message_preview(
        author=heading,
        avatar_url=avatar_url,
        content=content,
        reply=reply,
        media=media,
        jump_url=message.jump_url if config.jump_to_message else None,
        jump_label=tr(t"bot-starboard-render-original-message = Original message"),
    )
    footer: list[ui.TextLike] = [Text(t"{emoji_text(config.display_emoji)} {score:g}")]
    if raw_count != score:
        count = raw_count
        footer.append(
            tr(t"""
            starboard-post-reactions = {{ {NUMBER(count)} ->
                [one] {NUMBER(count)} reaction
               *[other] {NUMBER(count)} reactions
            }}
            """)
        )
    footer.append(mention(message.channel.id, kind="channel"))
    return ui.section(*preview, ui.note(Text.join(" · ", footer)), accent=config.colour)
