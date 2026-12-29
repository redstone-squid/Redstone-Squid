"""Follow a starboard post back to the message it shows."""

from typing import TYPE_CHECKING

from squid.core.posts.domain import StarboardEntryKey

if TYPE_CHECKING:
    from squid.core.starboard.models import OriginMessage
    from squid.runtime import BotApplication


async def mirrored_origin(application: BotApplication, message_id: int) -> OriginMessage | None:
    """Return the source message a starboard post shows, or None if this message is not a starboard post."""
    post = await application.posts.resolve(message_id)
    if post is None or post.resource_kind != "starboard_entry":
        return None
    key = StarboardEntryKey.parse(post.resource_key)
    state = await application.starboards.entry_state(key.starboard_id, key.origin_message_id)
    return None if state is None else state.origin
