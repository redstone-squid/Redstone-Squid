"""Connect durable session state to messages Discord can edit after a restart.

Promotion gives a delivered public message a bot-token edit handle and records its
coordinates. Recovery uses those coordinates to fetch the messages, then redraws restored
roots onto them. Ephemeral messages cannot be recovered through this path.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

import discord
from squid_ui.ext.discord.delivery import (
    Abandoned,
    DeliveryResult,
    EditHandle,
    MessageDeletedError,
    StaleHandleError,
    handle_for,
)
from squid_ui.ext.discord.durability.state import DurableAddress
from squid_ui.ext.discord.messages.payload import MessagePayload
from squid_ui.ext.discord.messages.root import MessageRoot


@dataclass(frozen=True, slots=True)
class Promoted:
    """A delivered message root now has portable coordinates and permanent edit authority."""

    address: DurableAddress
    handle: EditHandle


@dataclass(frozen=True, slots=True)
class NotDurable:
    """A delivery cannot be recovered safely after this process exits."""

    reason: str


type PromotionResult = Promoted | NotDurable


@dataclass(frozen=True, slots=True)
class RecoveredBinding:
    """One restored message root and the persisted message it must reclaim."""

    record_message_root_id: str
    message_root: MessageRoot
    address: DurableAddress


@dataclass(frozen=True, slots=True)
class Reconnected:
    """Every message root in a restored session was redrawn onto its Discord message."""

    record_message_root_ids: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Missing:
    """Discord definitively reported that one or more persisted messages are gone."""

    record_message_root_ids: tuple[str, ...]
    reasons: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Unreachable:
    """One or more persisted messages could not be reached temporarily."""

    record_message_root_ids: tuple[str, ...]
    reasons: tuple[str, ...]


type ReconnectResult = Reconnected | Missing | Unreachable


class DurableFrontend(Protocol):
    """A frontend that can promote live deliveries and reconnect restored sessions."""

    async def promote(self, message_root: MessageRoot, result: DeliveryResult) -> PromotionResult: ...

    async def reconnect(self, bindings: Sequence[RecoveredBinding]) -> ReconnectResult: ...


@dataclass(frozen=True, slots=True)
class _ResolvedBinding:
    binding: RecoveredBinding
    message: discord.Message


class DiscordFrontend:
    """Promote and reconnect durable message roots through bot-token Discord messages."""

    def __init__(self, client: discord.Client) -> None:
        self.client = client

    async def promote(self, message_root: MessageRoot, result: DeliveryResult) -> PromotionResult:
        """Trade a recoverable public delivery up to permanent bot-token authority."""
        message = result.message
        if message is None:
            return NotDurable("the delivery did not expose an addressable message")
        if result.ephemeral is True:
            return NotDurable("ephemeral Discord messages cannot be recovered")
        address = message_root.address
        if address is None or address.message_id != message.id or address.channel_id != message.channel.id:
            return NotDurable("the delivery result does not address this message root's message")

        try:
            durable_message = await self._normal_message(message)
        except discord.NotFound:
            return NotDurable("Discord no longer has the delivered message")
        except discord.Forbidden:
            return NotDurable("Discord denied access to the delivered message")

        handle = handle_for(durable_message)
        await message_root.adopt_handle(handle)
        guild_id = None if durable_message.guild is None else durable_message.guild.id
        # The mode is recorded, not re-derived on recovery: it decides whether the first edit
        # after a restart has legacy fields to clear.
        return Promoted(DurableAddress(durable_message.channel.id, durable_message.id, guild_id, handle.mode), handle)

    async def reconnect(self, bindings: Sequence[RecoveredBinding]) -> ReconnectResult:
        """Fetch all recorded messages before redrawing any restored root.

        Missing or inaccessible messages return a classified result before drawing begins.
        Once drawing starts, an error can leave earlier roots already updated: reconnection
        is not atomic across Discord messages. The caller owns failed-root cleanup.
        """
        resolved: list[_ResolvedBinding] = []
        missing: list[tuple[str, str]] = []
        unreachable: list[tuple[str, str]] = []

        for binding in bindings:
            try:
                message = await self._fetch_message(binding.address.channel_id, binding.address.message_id)
            except discord.NotFound:
                missing.append((binding.record_message_root_id, "Discord no longer has the channel or message"))
            except discord.Forbidden:
                unreachable.append((binding.record_message_root_id, "Discord denied access to the channel or message"))
            except discord.HTTPException:
                unreachable.append((binding.record_message_root_id, "Discord could not resolve the channel or message"))
            else:
                resolved.append(_ResolvedBinding(binding, message))

        if missing:
            return Missing(tuple(item[0] for item in missing), tuple(item[1] for item in missing))
        if unreachable:
            return Unreachable(tuple(item[0] for item in unreachable), tuple(item[1] for item in unreachable))

        for item in resolved:
            handle = handle_for(item.message, mode=item.binding.address.mode)

            async def edit(
                payload: MessagePayload,
                /,
                *,
                message: discord.Message = item.message,
                authority: EditHandle = handle,
            ) -> DeliveryResult:
                await authority.write(payload)
                return DeliveryResult(message, authority, message_id=message.id, ephemeral=False)

            try:
                result = await item.binding.message_root.send(edit)
            except discord.NotFound, MessageDeletedError:
                return Missing((item.binding.record_message_root_id,), ("Discord no longer has the message",))
            except discord.Forbidden, StaleHandleError:
                return Unreachable(
                    (item.binding.record_message_root_id,),
                    ("Discord denied permanent edit access to the message",),
                )
            except discord.HTTPException:
                return Unreachable(
                    (item.binding.record_message_root_id,),
                    ("Discord could not reconnect the message",),
                )
            if isinstance(result, Abandoned):
                return Unreachable(
                    (item.binding.record_message_root_id,),
                    ("the restored message root finished before it could reconnect",),
                )

        return Reconnected(tuple(binding.record_message_root_id for binding in bindings))

    async def _normal_message(self, message: discord.Message) -> discord.Message:
        """Return a message whose ``edit`` endpoint uses the bot token."""
        if type(message) is discord.Message:
            return message
        return await self._fetch_message(message.channel.id, message.id)

    async def _fetch_message(self, channel_id: int, message_id: int) -> discord.Message:
        channel = self.client.get_channel(channel_id)
        if channel is None:
            channel = await self.client.fetch_channel(channel_id)
        fetch_message = getattr(channel, "fetch_message", None)
        if fetch_message is None:
            message = f"Discord channel {channel_id} cannot contain messages"
            raise TypeError(message)
        return await fetch_message(message_id)
