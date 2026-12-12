"""Discord entity conversions shared by message controls, adopted views and modals."""

import discord
from squid_ui.content.entity import ConversationType, EntityKind, EntityRef
from squid_ui.errors import DrawInvariantError

CONVERSATION_TYPES = {
    ConversationType.GUILD_TEXT: discord.ChannelType.text,
    ConversationType.GUILD_VOICE: discord.ChannelType.voice,
    ConversationType.GUILD_CATEGORY: discord.ChannelType.category,
    ConversationType.GUILD_ANNOUNCEMENT: discord.ChannelType.news,
    ConversationType.GUILD_ANNOUNCEMENT_THREAD: discord.ChannelType.news_thread,
    ConversationType.GUILD_PUBLIC_THREAD: discord.ChannelType.public_thread,
    ConversationType.GUILD_PRIVATE_THREAD: discord.ChannelType.private_thread,
    ConversationType.GUILD_STAGE_VOICE: discord.ChannelType.stage_voice,
    ConversationType.GUILD_FORUM: discord.ChannelType.forum,
    ConversationType.GUILD_MEDIA: discord.ChannelType.media,
}


_DEFAULT_TYPES = {
    EntityKind.USER: discord.SelectDefaultValueType.user,
    EntityKind.ROLE: discord.SelectDefaultValueType.role,
    EntityKind.CONVERSATION: discord.SelectDefaultValueType.channel,
}
_DEFAULT_KINDS = {value: key for key, value in _DEFAULT_TYPES.items()}


def default_value(value: EntityRef) -> discord.SelectDefaultValue:
    """Build a native preselection from a portable reference."""
    kind = _DEFAULT_TYPES[value.kind]
    if not isinstance(value.id, int):
        message = "discord.py entity selects require integer snowflake ids"
        raise DrawInvariantError(message)
    return discord.SelectDefaultValue(id=value.id, type=kind)


def entity_ref(value: object) -> EntityRef:
    """Normalize native defaults and resolved select values, including partial channels."""
    if isinstance(value, discord.SelectDefaultValue):
        return EntityRef(_DEFAULT_KINDS[value.type], value.id)
    if isinstance(value, discord.Role):
        return EntityRef(EntityKind.ROLE, value.id)
    if isinstance(value, discord.User | discord.Member | discord.ClientUser):
        return EntityRef(EntityKind.USER, value.id)
    # Channel selects return application-command objects, independently of the guild cache.
    if isinstance(
        value,
        discord.abc.GuildChannel
        | discord.Thread
        | discord.app_commands.AppCommandChannel
        | discord.app_commands.AppCommandThread,
    ):
        return EntityRef(EntityKind.CONVERSATION, value.id)
    message = f"unsupported resolved entity {type(value).__name__}"
    raise TypeError(message)
