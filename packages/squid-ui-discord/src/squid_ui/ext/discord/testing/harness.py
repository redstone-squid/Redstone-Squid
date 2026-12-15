"""Discord doubles that record calls without opening a gateway connection."""

import inspect
import itertools
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Self, override

import discord
from squid_ui.ext.discord.delivery import DeliveryResult, EditHandle, MessageDestination, handle_for
from squid_ui.ext.discord.messages.payload import MessagePayload

_CALL_ORDER = itertools.count()


@dataclass(frozen=True, slots=True)
class CallRecord:
    """One invocation captured by a harness endpoint."""

    args: tuple[Any, ...]
    kwargs: dict[str, Any]
    _order: int = field(default_factory=_CALL_ORDER.__next__, init=False, repr=False, compare=False)


def _calls(*endpoints: AsyncCallRecorder) -> list[CallRecord]:
    """Merge endpoints in invocation order, respecting each recorder's reset."""
    return sorted((record for endpoint in endpoints for record in endpoint.records), key=lambda record: record._order)


class AsyncCallRecorder:
    """An async endpoint recording every call before returning or raising.

    Configured errors persist across calls until cleared. A callback, when present and no
    error is configured, supplies the result and may be synchronous or asynchronous.
    """

    def __init__(self, *, result: Any = None, error: BaseException | None = None, callback: Any = None) -> None:
        self.records: list[CallRecord] = []
        self.result = result
        self.error = error
        self.callback: Any = callback

    async def __call__(self, *args: Any, **kwargs: Any) -> Any:
        self.records.append(CallRecord(args, kwargs))
        if self.error is not None:
            raise self.error
        if self.callback is not None:
            callback_result = self.callback(*args, **kwargs)
            return await callback_result if inspect.isawaitable(callback_result) else callback_result
        return self.result

    @property
    def await_count(self) -> int:
        return len(self.records)

    @property
    def await_args(self) -> Any:
        return self.records[-1] if self.records else None

    @property
    def await_args_list(self) -> list[CallRecord]:
        return self.records

    @property
    def return_value(self) -> Any:
        return self.result

    @return_value.setter
    def return_value(self, value: Any) -> None:
        self.result = value

    @property
    def side_effect(self) -> Any:
        return self.error if self.error is not None else self.callback

    @side_effect.setter
    def side_effect(self, value: Any) -> None:
        self.error = value if isinstance(value, BaseException) else None
        self.callback = value if callable(value) else None

    def assert_awaited_once(self) -> None:
        assert len(self.records) == 1

    def assert_awaited_once_with(self, *args: Any, **kwargs: Any) -> None:
        assert self.records == [CallRecord(args, kwargs)]

    def assert_not_awaited(self) -> None:
        assert not self.records

    def reset_mock(self) -> None:
        """Clear records while retaining the endpoint's configured result and fault."""
        self.records.clear()


@dataclass(slots=True)
class _Identity:
    id: int
    send: AsyncCallRecorder = field(default_factory=AsyncCallRecorder)


@dataclass(frozen=True, slots=True)
class _MessageFlags:
    components_v2: bool
    ephemeral: bool


@dataclass(frozen=True, slots=True)
class _InteractionResult:
    type: discord.InteractionResponseType
    message_id: int | None
    ephemeral: bool
    resource: None = None

    def is_ephemeral(self) -> bool:
        return self.ephemeral

    def is_thinking(self) -> bool:
        return self.type is discord.InteractionResponseType.deferred_channel_message


class _InteractionResponseHarness:
    def __init__(self, interaction: InteractionHarness) -> None:
        self._interaction = interaction
        self._done = False
        self.type: discord.InteractionResponseType | None = None
        self.edit_message = self._responds(discord.InteractionResponseType.message_update)
        self.defer = self._responds(discord.InteractionResponseType.deferred_message_update)
        self.send_message = self._responds(discord.InteractionResponseType.channel_message)
        self.send_modal = self._responds(discord.InteractionResponseType.modal)
        self.pong = self._responds(discord.InteractionResponseType.pong)

    def is_done(self) -> bool:
        return self._done

    def _responds(self, kind: discord.InteractionResponseType) -> AsyncCallRecorder:
        endpoint = AsyncCallRecorder()

        async def record(*_args: Any, **kwargs: Any) -> _InteractionResult | None:
            interaction = self._interaction
            if self._done:
                raise discord.InteractionResponded(interaction.source)
            command = interaction.type is discord.InteractionType.application_command
            if command and kind is discord.InteractionResponseType.message_update:
                return None
            self._done = True
            self.type = kind
            if kind is discord.InteractionResponseType.deferred_message_update and (command or kwargs.get("thinking")):
                self.type = discord.InteractionResponseType.deferred_channel_message
            if self.type in (
                discord.InteractionResponseType.channel_message,
                discord.InteractionResponseType.deferred_channel_message,
            ):
                reply = interaction._reply(kwargs, original=True)
                for endpoint in (interaction.original_response, interaction.edit_original_response):
                    if endpoint.result is interaction.message:
                        endpoint.result = reply
                if self.type is discord.InteractionResponseType.deferred_channel_message:
                    interaction._pending_reply = reply
                    return _InteractionResult(self.type, None, reply.flags.ephemeral)
                return _InteractionResult(self.type, reply.id, reply.flags.ephemeral)
            if self.type is discord.InteractionResponseType.message_update:
                interaction.message_harness._apply_view(kwargs.get("view"))
            return _InteractionResult(self.type, None, ephemeral=False)

        endpoint.callback = record
        return endpoint


_REPLY_IDS = itertools.count(1_000)


class _InteractionCall(AsyncCallRecorder):
    def __init__(self, interaction: InteractionHarness, *, result: Any = None) -> None:
        super().__init__(result=result)
        self._interaction = interaction


class _FollowupSend(_InteractionCall):
    """Discord.py always waits for application webhook sends."""

    @override
    async def __call__(self, *args: Any, **kwargs: Any) -> Any:
        result = await super().__call__(*args, **kwargs)
        pending = self._interaction._pending_reply
        self._interaction._pending_reply = None
        if isinstance(result, MessageHarness):
            self._interaction._messages[result.id] = result
        if result is not None or self.callback is not None:
            return result
        if pending is None:
            return self._interaction._reply(kwargs)
        # Discord still completes a thinking defer on the first direct
        # follow-up. Its ID and visibility were fixed by the defer.
        pending._apply_view(kwargs.get("view"))
        return pending


class _OriginalCall(_InteractionCall):
    """A successful original edit or deletion consumes a pending deferral."""

    @override
    async def __call__(self, *args: Any, **kwargs: Any) -> Any:
        message = await super().__call__(*args, **kwargs)
        self._interaction._pending_reply = None
        if isinstance(message, MessageHarness):
            message._apply_view(kwargs.get("view"))
        return message


class _FollowupWrite(_InteractionCall):
    """An edit or deletion by ID can also complete the deferred original."""

    @override
    async def __call__(self, *args: Any, **kwargs: Any) -> Any:
        result = await super().__call__(*args, **kwargs)
        message_id = args[0] if args else kwargs["message_id"]
        pending = self._interaction._pending_reply
        if pending is not None and pending.id == message_id:
            self._interaction._pending_reply = None
        if self is self._interaction.followup.delete_message or result is not None or self.callback is not None:
            return result
        messages = self._interaction._messages
        if message_id not in messages:
            messages[message_id] = MessageHarness(message_id=message_id, components_v2=False)
        message = messages[message_id]
        message._apply_view(kwargs.get("view"))
        return message


@dataclass(slots=True)
class _FollowupHarness:
    send: AsyncCallRecorder
    edit_message: AsyncCallRecorder
    delete_message: AsyncCallRecorder


class MessageHarness:
    """A message-shaped source with recorded edit and delete calls.

    Interaction replies track visibility and Components V2 mode. Message content
    and deletion are not simulated. Configure errors to test unavailable messages.
    """

    def __init__(
        self,
        *,
        message_id: int = 99,
        ephemeral: bool = False,
        channel_id: int = 5,
        guild_id: int | None = 7,
        components_v2: bool = True,
    ) -> None:
        self.id = message_id
        self.flags = _MessageFlags(components_v2, ephemeral)
        self.channel = _Identity(channel_id)
        self.guild = None if guild_id is None else _Identity(guild_id)
        self.jump_url = f"https://discord.com/channels/{guild_id or '@me'}/{channel_id}/{message_id}"
        self.edit = AsyncCallRecorder(result=self)
        self.delete = AsyncCallRecorder()

    def _apply_view(self, view: discord.ui.View | discord.ui.LayoutView | None) -> None:
        if view is not None and view.has_components_v2():
            self.flags = _MessageFlags(components_v2=True, ephemeral=self.flags.ephemeral)

    @property
    def source(self) -> Any:
        """The message-shaped object passed to production code."""
        return self

    @property
    def edits(self) -> list[CallRecord]:
        return self.edit.records

    @property
    def deletions(self) -> list[CallRecord]:
        return self.delete.records

    def fail_edits_with(self, error: BaseException | None) -> Self:
        """Inject `error` into subsequent edits, or clear the fault with `None`."""
        self.edit.error = error
        return self


class InteractionHarness:
    """A stateful Discord interaction harness.

    Defaults to a component interaction. For application commands, `message` is
    absent and `message_id` identifies the initial reply. Pass `.source` to
    production code and inspect calls on the harness.
    """

    def __init__(
        self,
        user_id: int = 1,
        *,
        message_id: int = 99,
        expired: bool = False,
        components_v2: bool = True,
        ephemeral: bool = False,
        interaction_type: discord.InteractionType = discord.InteractionType.component,
        client: Any = None,
    ) -> None:
        self.type = interaction_type
        self.user = _Identity(user_id)
        self.message_harness = MessageHarness(message_id=message_id, components_v2=components_v2, ephemeral=ephemeral)
        self.message = None if self.type is discord.InteractionType.application_command else self.message_harness.source
        self.client = client
        self.channel = self.message_harness.channel
        self.channel_id = self.channel.id
        self.guild: Any = self.message_harness.guild
        self.guild_id = self.guild.id if self.guild is not None else None
        self.locale = "en-US"
        self.guild_locale = "en-US"
        self.extras: dict[Any, Any] = {}
        self.command: Any = None
        self.response = _InteractionResponseHarness(self)
        self._pending_reply: MessageHarness | None = None
        self._messages = {message_id: self.message_harness}
        self.followup = _FollowupHarness(_FollowupSend(self), _FollowupWrite(self), _FollowupWrite(self))
        self.original_response = AsyncCallRecorder(result=self.message)
        self.edit_original_response = _OriginalCall(self, result=self.message)
        self.delete_original_response = _OriginalCall(self)
        self.expires_at = datetime.now(UTC) + timedelta(minutes=15)
        self.expired = expired

    def _reply(self, fields: dict[str, Any], *, original: bool = False) -> MessageHarness:
        view = fields.get("view")
        ephemeral = bool(fields.get("ephemeral"))
        components_v2 = view is not None and view.has_components_v2()
        if original and self.message is None:
            self.message_harness.flags = _MessageFlags(components_v2, ephemeral)
            return self.message_harness
        message_id = next(candidate for candidate in _REPLY_IDS if candidate not in self._messages)
        reply = MessageHarness(message_id=message_id, ephemeral=ephemeral, components_v2=components_v2)
        self._messages[message_id] = reply
        return reply

    @property
    def source(self) -> Any:
        """The interaction-shaped object passed to production code."""
        return self

    @property
    def edits(self) -> list[CallRecord]:
        return _calls(self.response.edit_message, self.followup.edit_message, self.edit_original_response)

    @property
    def sends(self) -> list[CallRecord]:
        return _calls(self.response.send_message, self.followup.send)

    @property
    def deletions(self) -> list[CallRecord]:
        return _calls(self.followup.delete_message, self.delete_original_response)

    @property
    def modals(self) -> list[CallRecord]:
        return self.response.send_modal.records

    @property
    def deferrals(self) -> list[CallRecord]:
        return self.response.defer.records

    def is_expired(self) -> bool:
        return self.expired


class ContextHarness:
    """A minimal context source with typed send and reply records."""

    def __init__(self, *, message: MessageHarness | None = None, bot: Any = None, user_id: int = 1) -> None:
        self.message_harness = message if message is not None else MessageHarness()
        self.message = self.message_harness.source
        self.send = AsyncCallRecorder(result=self.message)
        self.reply = AsyncCallRecorder(result=self.message)
        self.bot = bot
        self.interaction: Any = None
        self.command: Any = None
        self.author = _Identity(user_id)
        self.guild: Any = None

    @property
    def source(self) -> Any:
        """The context-shaped object passed to production code."""
        return self

    @property
    def sends(self) -> list[CallRecord]:
        return self.send.records

    @property
    def replies(self) -> list[CallRecord]:
        return self.reply.records


def interaction_harness(
    user_id: int = 1,
    *,
    message_id: int = 99,
    expired: bool = False,
    components_v2: bool = True,
    ephemeral: bool = False,
    interaction_type: discord.InteractionType = discord.InteractionType.component,
) -> Any:
    """Build an interaction harness with an unconsumed response."""
    return InteractionHarness(
        user_id,
        message_id=message_id,
        expired=expired,
        components_v2=components_v2,
        ephemeral=ephemeral,
        interaction_type=interaction_type,
    )


def message_harness(
    *,
    message_id: int = 99,
    ephemeral: bool = False,
    channel_id: int = 5,
    guild_id: int | None = 7,
    components_v2: bool = True,
) -> Any:
    """Build a message harness whose edit result is its own source."""
    return MessageHarness(
        message_id=message_id,
        ephemeral=ephemeral,
        channel_id=channel_id,
        guild_id=guild_id,
        components_v2=components_v2,
    )


def delivered_to(message: Any, *, handle: EditHandle | None = None) -> MessageDestination:
    """A destination that hands `message` straight back — a send with no Discord in it.

    The message root ends up holding exactly the handle a real send would have given it, so tests
    about editing, refreshing and finishing can start from a delivered message root.
    """

    authority = handle if handle is not None else handle_for(message)

    async def send(payload: MessagePayload) -> DeliveryResult:
        return DeliveryResult(message, authority)

    return send


def http_error(status: int = 500, *, code: int = 0, message: str = "nope") -> discord.HTTPException:
    """A generic Discord failure, for the paths that only care that the write did not land."""

    @dataclass(frozen=True, slots=True)
    class Response:
        status: int
        reason: str

    response = Response(status, message)
    return discord.HTTPException(response, {"code": code, "message": message})  # type: ignore[arg-type]


def stale_http_error() -> discord.HTTPException:
    """Discord's way of saying the credentials behind a write are gone.

    Code 10015 specifically: an unknown webhook is what an expired interaction token looks
    like from the other side, and the recovery path keys on it rather than on the status.
    """
    return http_error(404, code=10015, message="Unknown Webhook")
