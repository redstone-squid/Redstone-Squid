"""Give commands and component callbacks one interface for replies and acknowledgement.

A Request brings together the invoking user, locale, application-owner scope, and native
Discord source. Its response ledger records managed deferral, delivered responses, and
modal opening. Helpers resolving the same source share that record, so the first reply
can complete a deferral and later replies use follow-ups without acknowledging twice.

The source owns its request. For sources without writable storage, concurrent
callers share the request while it is in use.
"""

import asyncio
import weakref
from collections.abc import Awaitable, Callable, Hashable, Sequence
from contextlib import suppress
from copy import copy
from dataclasses import dataclass, field, replace
from functools import partial
from typing import TYPE_CHECKING, Any, Generic, Literal, TypeVar, Unpack, cast, overload

import discord
from discord import app_commands
from discord.ext import commands
from squid_i18n import Text
from squid_reactivity.transactions import Transaction
from squid_ui import paragraph
from squid_ui.content.text import Localization, localization_scope
from squid_ui.ext.discord import live
from squid_ui.ext.discord.acknowledgement import defer_once, watch_acknowledgement
from squid_ui.ext.discord.actions import ActionResponder
from squid_ui.ext.discord.command_tree import CommandTree
from squid_ui.ext.discord.contracts import FacadeContent, Private, RequestSource, Visibility
from squid_ui.ext.discord.delivery import (
    DeleteHandle,
    DeliveryAbandoned,
    DeliveryResult,
    EditHandle,
    MessageDeletedError,
    MessageDestination,
    Replyable,
    StaleHandleError,
    _InteractionDestination,
    handle_for,
    handle_from,
    reply_to,
    respond_to,
    send_to,
)
from squid_ui.ext.discord.lifetime import Lifetime
from squid_ui.ext.discord.messages.payload import MessagePayload
from squid_ui.ext.discord.modal import build_form_modal
from squid_ui.ext.discord.response import Response, ResponseOverrides, ResponseResult
from squid_ui.ext.discord.target_types import ComponentsV2Target
from squid_ui.interactions import ActionEvent
from squid_ui.interactions.forms import Form, FormResult, FormSpec
from squid_ui.runtime.definition import Component

if TYPE_CHECKING:
    from squid_ui.ext.discord.facade import Scope
    from squid_ui.ext.discord.messages.root import AnyMessageRoot, MessageRoot
    from squid_ui.ext.discord.runtime import DiscordUIRuntime
    from squid_ui.ext.discord.sessions import Session

type Deferral = Literal["private", "public"]
type SourceKind = Literal["interaction", "context", "message"]
type RequestOrigin[ContextT = object] = RequestSource | ActionEvent[ContextT]
"""Anything a request can be resolved from: a native source, or a component event."""

FORM_TIMEOUT = 3600.0
"""Seconds a form opened by `Request.form` can be submitted for.

Discord never says that a reader dismissed a modal, so without a limit discord.py keeps
every abandoned form, with its callbacks and request, for the life of the process.
"""

_MEMO_KEY = "squid_ui.ext.discord.request"
_MEMO: weakref.WeakKeyDictionary[Any, _RequestMemo] = weakref.WeakKeyDictionary()


@dataclass(frozen=True, slots=True)
class _SourceDetails:
    """Normalize native and structural sources once at the Discord adapter boundary."""

    native: RequestSource
    kind: SourceKind
    user: discord.User | discord.Member
    guild: discord.Guild | None
    channel: discord.abc.Messageable | discord.CategoryChannel | discord.ForumChannel | None
    interaction: discord.Interaction[Any] | None = None
    context: Replyable | None = None
    message: discord.Message | None = None
    command: Any = None

    @classmethod
    def read(cls, source: RequestSource) -> _SourceDetails:
        match source:
            case discord.Interaction():
                return cls(
                    source,
                    "interaction",
                    source.user,
                    source.guild,
                    source.channel,
                    interaction=source,
                    command=source.command,
                )
            case commands.Context():
                return cls(
                    source,
                    "context",
                    source.author,
                    source.guild,
                    source.channel,
                    interaction=source.interaction,
                    context=source,
                    command=source.command,
                )
            case discord.Message():
                return cls(source, "message", source.author, source.guild, source.channel, message=source)
        # Structural contexts remain supported. Their adapters own conformance to
        # Discord's user/channel/interaction interfaces; reflection stays here.
        if hasattr(source, "response") and hasattr(source, "followup"):
            kind: SourceKind = "interaction"
            user = getattr(source, "user", None)
            interaction = cast(discord.Interaction[Any], source)
            context = None
        elif callable(getattr(source, "send", None)) and hasattr(source, "author"):
            kind = "context"
            user = getattr(source, "author", None)
            interaction = getattr(source, "interaction", None)
            context = source
        else:
            message = f"{type(source).__name__} is not an interaction, command context, or message"
            raise TypeError(message)
        if user is None:
            message = "request source identifies no user"
            raise TypeError(message)
        return cls(
            source,
            kind,
            user,
            getattr(source, "guild", None),
            getattr(source, "channel", None),
            interaction=interaction,
            context=context,
            command=getattr(source, "command", None),
        )


@dataclass(slots=True)
class _ResponseLedger:
    """One response slot shared by an interaction and its hybrid command context."""

    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    deferred: Deferral | None = None
    form_opened: bool = False
    audience: Visibility | None = None
    takes_over: bool = False
    """The first screen presented replaces the private message that was pressed."""


@dataclass(slots=True)
class _RequestMemo:
    """Serialize initialization while a locale resolver may yield to another handler."""

    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    ledger: _ResponseLedger = field(default_factory=_ResponseLedger)
    source_owned: bool = True
    request: Request[Any, Any] | weakref.ReferenceType[Request[Any, Any]] | None = None

    @classmethod
    def for_source(cls, source: object) -> _RequestMemo:
        storage = getattr(source, "extras", None)
        if not isinstance(storage, dict):
            storage = getattr(source, "__dict__", None)
        if isinstance(storage, dict):
            if not isinstance(memo := storage.get(_MEMO_KEY), cls):
                storage[_MEMO_KEY] = memo = cls()
            return memo
        try:
            if (memo := _MEMO.get(source)) is None:
                _MEMO[source] = memo = cls(source_owned=False)
        except TypeError:
            # Unhashable or not weak-referenceable.
            return cls()
        return memo


# A request exposes its client but never replaces it with another client type.
OwnerT = TypeVar("OwnerT", default=Any)
ClientT = TypeVar("ClientT", bound=discord.Client, covariant=True, default=discord.Client)


@dataclass(slots=True, eq=False, weakref_slot=True)
class Request(Generic[OwnerT, ClientT]):
    """One Discord source, its resolved owner and locale, and its facade response ledger.

    The native source determines how long delivery credentials remain usable. Native sends
    made outside this facade do not update the ledger.
    """

    _runtime: DiscordUIRuntime[ClientT]
    _scope: Scope[OwnerT, ClientT]
    _source: _SourceDetails
    localization: Localization
    root: MessageRoot | None = None
    """The message root whose control raised this request, when it came from a click."""
    _transaction: Transaction | None = None
    _ledger: _ResponseLedger = field(default_factory=_ResponseLedger)
    acting_user: discord.User | discord.Member | None = None

    @property
    def source(self) -> RequestSource:
        return self._source.native

    @property
    def kind(self) -> SourceKind:
        return self._source.kind

    @property
    def runtime(self) -> DiscordUIRuntime[ClientT]:
        return self._runtime

    @property
    def scope(self) -> Scope[OwnerT, ClientT]:
        return self._scope

    @property
    def owner(self) -> OwnerT:
        """The application object whose scope tracks what this request opens."""
        return self.scope.owner

    @property
    def client(self) -> ClientT:
        """The Discord client that owns this dispatch."""
        return self.runtime.client

    @property
    def user(self) -> discord.User | discord.Member:
        """The effective user selected by the host for application logic."""
        return self.acting_user or self.invoker

    @property
    def invoker(self) -> discord.User | discord.Member:
        """The native caller who owns responses and controls."""
        return self._source.user

    @property
    def guild(self) -> discord.Guild | None:
        """The guild this request arrived in, if any."""
        return self._source.guild

    @property
    def channel(self) -> discord.abc.Messageable | discord.CategoryChannel | discord.ForumChannel | None:
        """The channel this request arrived in, if any."""
        return self._source.channel

    @property
    def interaction(self) -> discord.Interaction[ClientT] | None:
        """The native interaction, including one carried by a hybrid context."""
        return self._source.interaction

    @property
    def context(self) -> Replyable | None:
        return self._source.context

    @property
    def message(self) -> discord.Message | None:
        return self._source.message

    @property
    def command(self) -> Any:
        return self._source.command

    @property
    def session(self) -> Session | None:
        """The session the raising control's root belongs to, for click-origin requests."""
        return None if self.root is None else self.runtime.sessions.session_for(self.root)

    @property
    def locale(self) -> str | None:
        """The resolved locale identifier."""
        return self.localization.locale

    @property
    def responded(self) -> bool:
        """Whether this request has produced a response through the facade."""
        return self._ledger.form_opened or self._ledger.audience is not None

    @property
    def deferred(self) -> Deferral | None:
        """How this request was acknowledged, which fixes the audience of what follows."""
        return self._ledger.deferred

    @property
    def audience(self) -> Visibility | None:
        """The audience fixed by deferral or the first delivered response, if any."""
        if self.deferred is not None:
            return "personal" if self.deferred == "private" else "public"
        return self._ledger.audience

    def mention(self, command: app_commands.Command[Any, ..., Any] | str) -> Text:
        """Text that puts `command` in the reader's message box; see `CommandTree.mention`."""
        tree = getattr(self.client, "tree", None)
        if isinstance(tree, CommandTree):
            return tree.mention(command, guild=self.guild)
        return CommandTree.unknown(command if isinstance(command, str) else command.qualified_name)

    def destination(
        self,
        audience: Visibility,
        *,
        files: Sequence[discord.File] = (),
        allowed_mentions: discord.AllowedMentions | None = None,
    ) -> MessageDestination:
        """Build the source-appropriate destination for one audience, honouring the ledger.

        The first delivery after a managed defer completes it; later ones are follow-ups.
        """
        mentions = discord.AllowedMentions.none() if allowed_mentions is None else allowed_mentions

        async def defer() -> None:
            if self.interaction is not None and not self.interaction.response.is_done():
                await self.defer("public" if audience == "public" else "private")

        async def send(payload: MessagePayload, files: Sequence[discord.File]) -> DeliveryResult:
            # Loading the screen or the route watchdog can defer after destination creation.
            self._response_overrides({"audience": audience})
            interaction = self.interaction
            if (
                not self.responded
                and interaction is not None
                and self.deferred is not None
                # An update deferral has no placeholder: its original response is the pressed message.
                and interaction.response.type is discord.InteractionResponseType.deferred_channel_message
            ):
                inner = respond_to(
                    interaction,
                    ephemeral=isinstance(audience, Private) or audience == "personal",
                    wait=True,
                    files=files,
                    allowed_mentions=mentions,
                    complete_deferred=True,
                )
            elif isinstance(audience, Private):
                inner = self._private_destination(audience, files=files, allowed_mentions=mentions)
            else:
                inner = self._ordinary_destination(
                    personal=audience == "personal", files=files, allowed_mentions=mentions
                )
            result = await inner(payload)
            if not self.responded:
                self._ledger.audience = audience
            return result

        async def deliver(payload: MessagePayload) -> DeliveryResult:
            if self.responded or self.interaction is None:
                return await send(payload, files)
            # Keep the watchdog free to defer while local files are read.
            uploads = files
            if payload.assets:
                uploads = await payload.prepare_files(additional=files)
                payload = replace(payload, assets=())
            # Only the first successful send can complete the deferred original.
            async with self._ledger.lock:
                return await send(payload, uploads)

        return _InteractionDestination(deliver, defer)

    def _ordinary_destination(
        self,
        *,
        personal: bool,
        files: Sequence[discord.File],
        allowed_mentions: discord.AllowedMentions,
    ) -> MessageDestination:
        if (context := self.context) is not None:
            ephemeral = personal and self.interaction is not None
            return reply_to(context, ephemeral=ephemeral, files=files, allowed_mentions=allowed_mentions)
        if self.kind == "interaction" and (interaction := self.interaction) is not None:
            return respond_to(
                interaction,
                ephemeral=personal,
                wait=True,
                files=files,
                allowed_mentions=allowed_mentions,
            )
        message = self.message
        assert message is not None

        async def reply(payload: MessagePayload) -> DeliveryResult:
            delivered = await message.reply(
                files=await payload.prepare_files(additional=files),
                allowed_mentions=allowed_mentions,
                mention_author=False,
                **payload._send_fields(),
            )
            return DeliveryResult(
                delivered,
                handle_for(delivered, mode=payload.mode),
                follow_up=send_to(message.channel, allowed_mentions=allowed_mentions),
            )

        return reply

    def _private_destination(
        self,
        audience: Private,
        *,
        files: Sequence[discord.File],
        allowed_mentions: discord.AllowedMentions,
    ) -> MessageDestination:
        # Context.send falls back to the public channel after interaction expiry.
        if (interaction := self.interaction) is not None:
            return respond_to(
                interaction,
                ephemeral=True,
                wait=True,
                files=files,
                allowed_mentions=allowed_mentions,
            )
        if (context := self.context) is not None and self.guild is None:
            return reply_to(context, ephemeral=True, files=files, allowed_mentions=allowed_mentions)
        if self.kind == "message" and self.guild is None:
            return self._ordinary_destination(personal=False, files=files, allowed_mentions=allowed_mentions)

        private = send_to(self.invoker, files=files, allowed_mentions=allowed_mentions)
        public = self._ordinary_destination(personal=False, files=(), allowed_mentions=allowed_mentions)

        async def deliver(payload: MessagePayload) -> DeliveryResult:
            try:
                result = await private(payload)
            except discord.Forbidden:
                notice = self.scope.render(
                    paragraph(self.runtime.defaults.chrome.dm_unavailable),
                    localization=self.localization,
                )
                await public(notice)
                raise DeliveryAbandoned from None
            confirmation = self.scope.render(
                [
                    paragraph(self.runtime.defaults.chrome.sent_privately),
                    paragraph(audience.reason),
                ],
                localization=self.localization,
            )
            await public(confirmation)
            return result

        return deliver

    @overload
    async def respond[ComponentT: Component[ComponentsV2Target, Request[Any, Any]]](
        self,
        content: ComponentT | Response[ComponentT],
        *,
        files: Sequence[discord.File] = (),
        parent: MessageRoot | None = None,
        session_key: Hashable | None = None,
        **overrides: Unpack[ResponseOverrides],
    ) -> ResponseResult[ComponentT]: ...

    @overload
    async def respond(
        self,
        content: FacadeContent[ClientT] | Response,
        *,
        files: Sequence[discord.File] = (),
        parent: MessageRoot | None = None,
        session_key: Hashable | None = None,
        **overrides: Unpack[ResponseOverrides],
    ) -> ResponseResult: ...

    # BasedPyright infers `Presented`'s parameter from a frozen dataclass field as if the field
    # were writable, so `ResponseResult[ComponentT]` is not a `ResponseResult`. The first overload
    # is the reason this ladder exists: it is what gives a component response its own type back.
    async def respond(  # pyright: ignore[reportInconsistentOverload]
        self,
        content: FacadeContent[ClientT] | Response[Any],
        *,
        files: Sequence[discord.File] = (),
        parent: MessageRoot | None = None,
        session_key: Hashable | None = None,
        **overrides: Unpack[ResponseOverrides],
    ) -> ResponseResult:
        """Present content through this request's scope and delivery policy.

        A managed defer fixes the audience for this request; an incompatible explicit
        audience raises. Each Screen instance may be presented only once, including attempts
        that fail before delivery, so construct a fresh instance when retrying.
        """
        return await self._respond_in_scope(
            self.scope, content, files=files, parent=parent, session_key=session_key, **overrides
        )

    async def _respond_in_scope[DestinationOwnerT](
        self,
        scope: Scope[DestinationOwnerT, ClientT],
        content: FacadeContent[ClientT] | Response[Any],
        *,
        files: Sequence[discord.File] = (),
        parent: MessageRoot | None = None,
        session_key: Hashable | None = None,
        **overrides: Unpack[ResponseOverrides],
    ) -> ResponseResult:
        resolved: FacadeContent[ClientT]
        if isinstance(content, Response):
            overrides = {**content._options, **overrides}
            resolved = content.content
        else:
            resolved = content
        return await scope._respond_resolved(
            self,
            resolved,
            overrides=overrides,
            files=files,
            parent=parent,
            session_key=session_key,
        )

    async def invoke_as(
        self,
        command: app_commands.Command[Any, ..., Any],
        member: discord.Member,
        permissions: discord.Permissions,
        arguments: dict[str, object],
    ) -> None:
        """Run a slash command with resolved options and this request's private reply ledger."""
        if self.interaction is None or self.deferred != "private":
            message = "Nested commands require a privately deferred interaction"
            raise RuntimeError(message)
        # Keep the original interaction intact for error handling and gateway listeners.
        interaction = copy(self.interaction)
        interaction.extras = {}
        interaction.user = member
        namespace = app_commands.Namespace(interaction, {}, [])
        vars(namespace).update(arguments)
        # Mirror discord.py's command tree after it resolves the interaction payload.
        native: Any = interaction
        native._cs_command = command
        native._cs_namespace = namespace
        native._permissions = permissions.value
        nested = replace(
            self,
            _source=replace(self._source, native=interaction, interaction=interaction, command=command),
            _scope=_binding_scope(self.runtime, command.binding) if command.binding else self.runtime.app,
            acting_user=member,
        )
        _RequestMemo.for_source(interaction).request = nested
        await native.command._invoke_with_namespace(interaction, namespace)

    def _response_overrides(self, overrides: ResponseOverrides) -> ResponseOverrides:
        if self._ledger.form_opened:
            message = "a form response cannot be followed by message content in the same dispatch"
            raise RuntimeError(message)
        if self.acting_user is not None and self.deferred == "private":
            overrides = {**overrides, "audience": "personal"}
        explicit = overrides.get("audience")
        if self.deferred is not None:
            compatible = explicit in (None, "personal") or isinstance(explicit, Private)
            if self.deferred == "public":
                compatible = explicit in (None, "public")
            if not compatible:
                message = "response audience conflicts with the managed defer"
                raise RuntimeError(message)
            if explicit is None:
                overrides = {**overrides, "audience": "personal" if self.deferred == "private" else "public"}
        interaction = self.interaction
        if interaction is not None and not self.responded and interaction.response.is_done():
            response_type = interaction.response.type
            if self.deferred is None and response_type is discord.InteractionResponseType.deferred_channel_message:
                message = "the interaction was deferred outside this request ledger"
                raise RuntimeError(message)
        return overrides

    def _take_over_pressed(self) -> None:
        """Let the screen this request opens replace the pressed message, if it is private."""
        interaction = self.interaction
        if interaction is None or interaction.message is None or not interaction.message.flags.ephemeral:
            return
        self._ledger.takes_over = True
        # Errors and other text still arrive as separate private replies.
        self._ledger.deferred = "private"

    def _takeover(self, beside: MessageDestination) -> MessageDestination:
        """Deliver a screen into the pressed message, or through `beside` when it cannot be used."""
        interaction = self.interaction
        if interaction is None or not self._ledger.takes_over:
            return beside

        async def deliver(payload: MessagePayload) -> DeliveryResult:
            async with self._ledger.lock:
                message, handle = interaction.message, handle_from(interaction)
                if not self.responded and message is not None and handle is not None:
                    write = partial(handle.write, payload)
                    shown = live.find_message(message.id)
                    try:
                        await (write() if shown is None else shown._hand_over(message.id, write))
                    except StaleHandleError:
                        pass  # The reader dismissed the message first.
                    else:
                        self._ledger.audience = "personal"
                        follow_up = respond_to(interaction, ephemeral=True, wait=True)
                        return DeliveryResult(message, handle, follow_up=follow_up)
            return await beside(payload)

        return _InteractionDestination(deliver, self.defer)

    def _pressed_reply(self) -> EditHandle | None:
        """The private message holding the pressed control, unless a live screen owns it."""
        interaction = self.interaction
        if interaction is None or (message := interaction.message) is None or not message.flags.ephemeral:
            return None
        return handle_from(interaction) if live.find_message(message.id) is None else None

    async def replace(self, content: FacadeContent[ClientT]) -> None:
        """Show static content in place of the private message whose button was pressed.

        Use it for the outcome of a prompt. Presses on public messages or live screens, and
        requests that did not come from a button, get a new private reply instead.
        """
        async with self._ledger.lock:
            if (handle := self._pressed_reply()) is not None:
                localization = self.localization
                if (personal := self.runtime.config.personal_localization) is not None:
                    localization = await personal(self)
                try:
                    await handle.write(self.scope.render(content, localization=localization))
                except MessageDeletedError:
                    pass  # The reader dismissed the prompt first, so send the outcome separately.
                else:
                    self._ledger.audience = "personal"
                    return
        await self.respond(content, audience="personal")

    async def dismiss(self) -> bool:
        """Delete the private message whose button was pressed.

        Returns False, leaving the request unanswered, where `replace` would send a new reply.
        """
        async with self._ledger.lock:
            interaction = self.interaction
            if interaction is None or (handle := self._pressed_reply()) is None:
                return False
            await defer_once(interaction)
            with suppress(MessageDeletedError):
                await cast(DeleteHandle, handle).delete()
            self._ledger.audience = "personal"
            return True

    async def defer(self, policy: Deferral = "private") -> None:
        """Acknowledge an interaction so the first later response completes it.

        Non-interaction sources are unchanged. Repeating a managed defer keeps its original
        policy. After the watchdog has acknowledged a slow press, this only fixes the audience.
        A press whose screen will replace its message is acknowledged without a placeholder.
        Any other response made outside this request cannot be deferred here.
        """
        interaction = self.interaction
        if interaction is not None and self._ledger.takes_over:
            await defer_once(interaction)
            return
        if interaction is None or self.deferred is not None:
            return
        async with self._ledger.lock:
            if (
                await defer_once(interaction, ephemeral=policy == "private")
                or interaction.response.type is discord.InteractionResponseType.deferred_message_update
            ):
                self._ledger.deferred = policy
            elif self.deferred is None:
                message = "the interaction was already acknowledged outside this request ledger"
                raise RuntimeError(message)

    @overload
    async def form[FormT: Form[Any]](
        self,
        form: FormT,
        *,
        on_submit: Callable[[discord.Interaction[discord.Client], FormT], Awaitable[None]],
        on_invalid: Callable[[discord.Interaction[discord.Client], FormResult], Awaitable[None]],
    ) -> None: ...

    @overload
    async def form(self, form: discord.ui.Modal) -> None: ...

    @overload
    async def form(
        self,
        form: FormSpec[Any],
        *,
        on_submit: Callable[[discord.Interaction[discord.Client], dict[str, object]], Awaitable[None]] | None = None,
    ) -> None: ...

    async def form(
        self,
        form: Form[Any] | FormSpec[Any] | discord.ui.Modal,
        *,
        on_submit: Callable[[discord.Interaction[discord.Client], Any], Awaitable[None]] | None = None,
        on_invalid: Callable[[discord.Interaction[discord.Client], FormResult], Awaitable[None]] | None = None,
    ) -> None:
        """Open a modal as the initial acknowledgement, before deferring or responding.

        A typed Form needs both success and validation callbacks. For a FormSpec,
        supply on_submit to receive raw values, or use the spec's own SubmitEvent
        handler on a mounted request. Errors from these callbacks reach the installed error
        policy. Native modals handle their own submissions. An unsubmitted form stops working
        after an hour.
        """
        interaction = self.interaction
        if interaction is None:
            message = "forms require an interaction request"
            raise TypeError(message)
        async with self._ledger.lock:
            if interaction.response.is_done() or self.responded:
                message = "a form must be the interaction's initial response"
                raise RuntimeError(message)
            if on_invalid is not None and not isinstance(form, Form):
                message = "on_invalid requires a typed Form"
                raise TypeError(message)
            if isinstance(form, discord.ui.Modal):
                if on_submit is not None:
                    message = "native modals handle submission in Modal.on_submit"
                    raise TypeError(message)
                modal = form
            elif not isinstance(form, Form | FormSpec):
                message = "expected a Form, FormSpec or native Modal"
                raise TypeError(message)
            elif isinstance(form, FormSpec) and on_submit is None:
                if self.root is None:
                    message = "a command FormSpec requires on_submit to receive the raw submission"
                    raise TypeError(message)
                await ActionResponder(interaction, self.root).present_form(form)
                self._ledger.form_opened = True
                return
            else:
                if on_submit is None or (isinstance(form, Form) and on_invalid is None):
                    message = "typed forms require submission and invalid-input handlers"
                    raise TypeError(message)
                spec = form.spec() if isinstance(form, Form) else form
                localization = self.localization
                config = self.root.config if self.root is not None else self.runtime.defaults
                chrome = config.chrome
                if self.root is None:
                    chrome = self.runtime.response_defaults.resolve(self.invoker.id).chrome or chrome

                async def submit(current: discord.Interaction[discord.Client], values: dict[str, object]) -> None:
                    async with watch_acknowledgement(current):
                        try:
                            with localization_scope(localization):
                                if isinstance(form, FormSpec):
                                    await on_submit(current, values)
                                    return
                                result = await spec.evaluate(values, chrome=chrome)
                                if result.errors:
                                    assert on_invalid is not None
                                    await on_invalid(current, result)
                                else:
                                    await on_submit(current, form.bound(result.values))
                        except Exception as error:
                            if self.root is not None:
                                await self.root.handle_error(current, error, "form")
                            else:
                                failed = await _resolve_request(current)
                                await self.runtime.handle_request_error(failed, error, "form")

                modal = build_form_modal(
                    spec,
                    on_submit=submit,
                    timeout=FORM_TIMEOUT,
                    localization=localization,
                    limits=config.target.limits.components,
                    strict=config.strict,
                    adapter=config.target.adapter,
                )
            await interaction.response.send_modal(modal)
            self._ledger.form_opened = True


@overload
async def request[ClientT: discord.Client](source: discord.Interaction[ClientT]) -> Request[Any, ClientT]: ...


@overload
async def request[BotT: commands.Bot](source: commands.Context[BotT]) -> Request[Any, BotT]: ...


@overload
async def request[ContextT](source: RequestOrigin[ContextT]) -> Request[Any]: ...


async def request[ContextT](source: RequestOrigin[ContextT]) -> Request[Any, Any]:
    """Resolve the one request for a source, inferring its owner from Discord dispatch.

    Commands inherit their binding's registered scope; component events inherit their root's
    scope. Unbound sources use the application scope until an owner claims them before a
    response. For listeners without a command binding, use `self.ui.request(source)`.
    Missing or closed command-owner scopes raise instead of falling back to the application.
    """
    return await _resolve_request(source)


def _command_binding(command: object) -> object | None:
    """Read only discord.py command objects; arbitrary source attributes are not ownership."""
    if isinstance(command, commands.Command):
        return command.cog
    if isinstance(command, app_commands.Command):
        return command.binding
    return None


def _binding_scope(runtime: DiscordUIRuntime[Any], binding: object) -> Scope[Any, Any]:
    # Class-body groups organize commands but do not own panel lifetimes.
    return runtime.app if isinstance(binding, app_commands.Group) else runtime.scope_for(binding)


async def _request_for_binding[ContextT](source: RequestOrigin[ContextT], binding: object | None) -> Request[Any, Any]:
    """Apply the wrapper's actual binding, including context-menu and autocomplete callbacks."""
    runtime = Lifetime.runtime_for(source)
    scope = runtime.app if binding is None else _binding_scope(runtime, binding)
    return await _resolve_request(source, scope=scope)


@overload
async def _resolve_request[OwnerT, ClientT: discord.Client, ContextT](
    source: RequestOrigin[ContextT], *, scope: Scope[OwnerT, ClientT], root: AnyMessageRoot | None = None
) -> Request[OwnerT, ClientT]: ...


@overload
async def _resolve_request[ContextT](
    source: RequestOrigin[ContextT], *, scope: None = None, root: AnyMessageRoot | None = None
) -> Request[Any, Any]: ...


async def _resolve_request[ContextT](
    source: RequestOrigin[ContextT], *, scope: Scope[Any, Any] | None = None, root: AnyMessageRoot | None = None
) -> Request[Any, Any]:
    """Share source normalization and memoization between inferred and bound resolution."""
    localization: Localization | None = None if root is None else root.localization
    if isinstance(source, ActionEvent):
        responder = source.responder
        if not isinstance(responder, ActionResponder):
            frontend = source.metadata.get("frontend", type(responder).__name__)
            message = f"this event came from frontend {frontend!r}, not Discord"
            raise LookupError(message)  # noqa: TRY004
        native = responder.interaction
        root = responder.message_root
        localization = root.localization
    else:
        native = source
    details = _SourceDetails.read(native)
    runtime = Lifetime.runtime_for(native)
    memo = _RequestMemo.for_source(native)
    async with memo.lock:
        if scope is not None:
            scope._require_live()
            if scope.runtime is not runtime:
                message = "the request source belongs to a different Discord runtime"
                raise ValueError(message)
        inferred: Scope[Any, Any] | None = None
        if root is not None:
            inferred = runtime.scope_of_root(root)
        elif (binding := _command_binding(details.command)) is not None:
            inferred = _binding_scope(runtime, binding)
        if scope is not None and inferred is not None and scope is not inferred:
            message = "the request source belongs to a different UI scope"
            raise ValueError(message)
        selected = scope if scope is not None else inferred
        found = memo.request() if isinstance(memo.request, weakref.ReferenceType) else memo.request
        if found is not None:
            found.scope._require_live()
            if root is not None and found.root is None and selected is not None and found.scope is not selected:
                # Another source, such as a slash command, acting on a screen through `Screen.act`.
                # The screen's action runs in its own scope, sharing the command's reply ledger.
                return replace(found, _scope=selected, root=root, localization=root.localization)
            if selected is not None and found.scope is not selected:
                if found.scope is not runtime.app or found.responded:
                    message = "the request already belongs to a different UI scope"
                    raise ValueError(message)
                found._scope = selected
            if root is not None and found.root is not root:
                if found.root is not None:
                    # Handling a child result uses the parent's screen and locale.
                    # Keep the original request on the child and share its reply ledger.
                    return replace(found, root=root, localization=root.localization)
                found.root = root
                found.localization = root.localization
            return found
        if localization is None:
            localization = runtime.defaults.localization
            if runtime.localization is not None:
                localization = await runtime.localization(native)
        selected = runtime.app if selected is None else selected
        selected._require_live()
        authority = details.interaction
        ledger = memo.ledger if authority is None or authority is native else _RequestMemo.for_source(authority).ledger
        resolved = Request[Any, Any](runtime, selected, details, localization, root, _ledger=ledger)
        # A strong request in the weak-key fallback would keep its own source alive.
        memo.request = resolved if memo.source_owned else weakref.ref(resolved)
        return resolved


__all__ = ["Deferral", "Request", "RequestOrigin", "SourceKind", "request"]
