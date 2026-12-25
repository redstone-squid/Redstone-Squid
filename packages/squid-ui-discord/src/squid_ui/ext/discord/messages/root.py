"""Bind a live component tree to one Discord message and dispatch its local actions.

MessageRoot owns configuration, refresh and closure. The presenter stages
renders, delivery writes them, and publication tracks the live generation.
Dispatch runs access checks, action policy, guards and the handler transaction.
"""

import logging
import secrets
import weakref
from collections.abc import Awaitable, Callable, Generator, Mapping, Sequence
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from dataclasses import field as dataclass_field
from typing import Any, Unpack, cast, overload

import discord
from squid_reactivity.topics import CellAddress, DependencyAddress
from squid_reactivity.transactions import current_origin, current_transaction
from squid_ui import chrome, nav
from squid_ui.content.text import Localization, TextLike, localization_scope
from squid_ui.errors import FailureCollector, LayoutSearchExhaustedError, UnsolvableLayoutError
from squid_ui.ext.discord import delivery as deliver
from squid_ui.ext.discord._shutdown import Shutdown
from squid_ui.ext.discord.access import AccessPolicy, OutsiderAnswer
from squid_ui.ext.discord.acknowledgement import watch_acknowledgement
from squid_ui.ext.discord.adapter import require_discord_py_target
from squid_ui.ext.discord.capabilities import DiscordAdapterCapability
from squid_ui.ext.discord.lifetime import CloseReason, DiscordUIRuntimeMissing, Lifetime
from squid_ui.ext.discord.messages.candidates import _Candidate, _SubmitBinding
from squid_ui.ext.discord.messages.contracts import (
    DEFAULT_MESSAGE_ROOT_CONFIG,
    CommittedHook,
    FinishHook,
    MessageAddress,
    MessageRootBehaviorOptions,
    MessageRootConfig,
    MessageRootSnapshot,
    PresentedHook,
    RenewEphemeral,
)
from squid_ui.ext.discord.messages.dispatch import (
    _Actions,
    _PressDispatch,
    _ScreenResultDispatch,
    _SubmitDispatch,
)
from squid_ui.ext.discord.messages.presenter import _DiscordBinding, _Presenter
from squid_ui.ext.discord.messages.reconciliation import _Send
from squid_ui.ext.discord.messages.wiring import AnyMountedView, _SelectionValues, control_id
from squid_ui.ext.discord.native_items import OverflowItem
from squid_ui.ext.discord.request import Request, _resolve_request
from squid_ui.ext.discord.target_types import ComponentsV2Target, DiscordPy27Adapter, DiscordPyAdapter, DiscordTarget
from squid_ui.interactions import ActionEvent, ActionMode
from squid_ui.interactions.forms import FormSpec, SubmitHandler
from squid_ui.interactions.guards import GuardLedger
from squid_ui.palette import Palette
from squid_ui.planning.result import PlanResult
from squid_ui.planning.target import AnyTarget, Target
from squid_ui.presentation_state import PresentationState
from squid_ui.profiling import (
    ActionStatus,
    NoOpProfiler,
    OperationKind,
    PresentationStatus,
    TraceLink,
    TraceResult,
    TraceStatus,
)
from squid_ui.runtime.definition import Component
from squid_ui.runtime.histories import HistoryRecorder
from squid_ui.runtime.owner import ComponentRuntime

logger = logging.getLogger(__name__)

_NOOP_PROFILER = NoOpProfiler()

type AnyMessageRoot = MessageRoot[Any, Any]
"""A mount for any render target and adapter.

`MessageRoot`'s type parameters both default, so a bare `MessageRoot` annotation silently means
`MessageRoot[ComponentsV2Target, DiscordPy27Adapter]` and rejects every other instantiation —
including `Self` inside `MessageRoot`'s own methods. Internal machinery that works for any mount
takes this instead; public signatures keep the precise generic.
"""


@dataclass(slots=True)
class _LifecycleHooks:
    """One mount's lifecycle observers, snapshotted per firing so hooks may register hooks.

    Presentation observers log failures. Finish observers collect failures in the
    terminal result after every callback has been attempted. Finish fires at most once.
    """

    presented: list[PresentedHook] = dataclass_field(default_factory=list)
    committed: list[CommittedHook] = dataclass_field(default_factory=list)
    finish: list[FinishHook] = dataclass_field(default_factory=list)
    finish_fired: bool = False

    def notify_presented(self, message_root: AnyMessageRoot) -> None:
        """Notify observers after Discord and the matching visible state commit."""
        for hook in tuple(self.presented):
            try:
                hook(message_root)
            except Exception:
                logger.exception("presented hook failed for mount %s", message_root.id)

    def notify_committed(self, message_root: AnyMessageRoot) -> None:
        """Notify observers after a complete application runtime commit."""
        for hook in tuple(self.committed):
            try:
                hook(message_root)
            except Exception:
                logger.exception("committed hook failed for mount %s", message_root.id)

    async def run_finish(self, message_root: AnyMessageRoot) -> None:
        # Snapshotted because a hook may register another, which belongs to no firing.
        if self.finish_fired:
            return
        self.finish_fired = True
        self.presented.clear()
        self.committed.clear()
        callbacks, self.finish = self.finish, []
        failures = FailureCollector("finish callbacks failed")
        for hook in callbacks:
            with failures:
                await hook(message_root)
        failures.raise_group()


class MessageRoot[
    RenderTargetT: DiscordTarget = ComponentsV2Target,
    AdapterT: DiscordPyAdapter = DiscordPy27Adapter,
]:
    """Own a component tree's presentation and local interactions on one Discord message.

    Construction prepares the runtime; send performs the first load, render, and delivery.
    State changes mark the root pending, and refresh presents them through retained edit
    authority or a new interaction. finish stops dispatch and hands service cleanup and
    callbacks to the configured execution host; wait observes that shutdown's result.
    """

    @overload
    def __init__(
        self: MessageRoot[ComponentsV2Target, DiscordPy27Adapter],
        component: Component[ComponentsV2Target, Request[Any, Any]],
        *,
        access: AccessPolicy,
        config: None = None,
        target: None = None,
        **overrides: Unpack[MessageRootBehaviorOptions],
    ) -> None: ...

    @overload
    def __init__(
        self,
        component: Component[RenderTargetT, Request[Any, Any]],
        *,
        access: AccessPolicy,
        target: Target[Any, Any, RenderTargetT, AdapterT],
        config: MessageRootConfig[Any, Any] | None = None,
        **overrides: Unpack[MessageRootBehaviorOptions],
    ) -> None: ...

    @overload
    def __init__(
        self,
        component: Component[RenderTargetT, Request[Any, Any]],
        *,
        access: AccessPolicy,
        config: MessageRootConfig[RenderTargetT, AdapterT],
        target: None = None,
        **overrides: Unpack[MessageRootBehaviorOptions],
    ) -> None: ...

    def __init__(
        self,
        component: Component[Any, Any],
        *,
        access: AccessPolicy,
        config: MessageRootConfig[Any, Any] | None = None,
        target: AnyTarget | None = None,
        **overrides: Unpack[MessageRootBehaviorOptions],
    ) -> None:
        """Bind a component to a message.

        `config` supplies every value at once -- a host that configures its mounts the same
        way builds one and reuses it -- and keywords override it for this mount. `access` is
        neither, because it names who may use this specific mount.
        """
        resolved_config = cast(
            MessageRootConfig[RenderTargetT, AdapterT],
            DEFAULT_MESSAGE_ROOT_CONFIG if config is None else config,
        )
        if target is not None:
            resolved_config = resolved_config.replace(target=cast(Target[Any, Any, RenderTargetT, AdapterT], target))
        config = resolved_config.replace(**overrides) if overrides else resolved_config
        self.config = config
        """What this mount was configured with, for a replacement that should match it."""
        self.id = secrets.token_urlsafe(6)
        self.component = cast(Component[RenderTargetT, Any], component)
        self.clock = config.clock
        self._born = self.clock()  # Diagnostics only; the presenter keeps the idle clock.
        self._presentation_values = tuple((var, var.get()) for var in config.presentation_variables)
        self.palette = config.palette
        self.chrome = config.chrome
        self.nav = config.nav if config.nav is not None else nav.auto
        self.runtime = ComponentRuntime(
            component,
            on_invalidate=lambda: self._presenter.publication.mark_dirty(),
            execution_host=config.execution_host,
            on_service_error=self._service_failed,
            context={
                chrome.current: self.chrome,
                chrome.localization: config.localization,
                nav.factory: self.nav,
            },
        )
        if not 0 < config.acknowledgement_timeout < 3:
            message = "a mount acknowledgement timeout must be greater than zero and below Discord's 3-second limit"
            raise ValueError(message)
        self.acknowledgement_timeout = config.acknowledgement_timeout
        self.pending_after = config.pending_after
        """How long an action carrying `BusySpec` may run before its interim paint appears."""
        self.guards = GuardLedger(now=self.clock)
        """Where stateful guards keep their counts; it lives and dies with this mount."""
        self.challenge = config.challenge
        """Who shows a guard's challenge and runs the press the actor approves, if anyone."""
        target = self.target = config.target
        """The message mode this mount owns for its whole life.

        A mount has one target: changing it means opening a replacement mount, not swapping
        a live message root's renderer out from under its action bindings.
        """
        self.limits = target.limits
        binding = _DiscordBinding.of(target)
        self.mode = binding.mode
        require_discord_py_target(target, binding.render_capability, "mount this message mode")
        require_discord_py_target(target, DiscordAdapterCapability.DISPATCH, "dispatch mounted interactions")
        require_discord_py_target(target, DiscordAdapterCapability.INTERACTION_DELIVERY, "deliver mounted interactions")
        """Which kind of Discord message this mount owns, for its whole life."""
        self.strict = config.strict
        self.timeout = config.timeout
        self.retain_routed_on_timeout = config.retain_routed_on_timeout
        if config.max_messages < 1:
            message = "max_messages must be at least 1"
            raise ValueError(message)
        self.max_messages = config.max_messages
        self.access = access
        self.answer_outsider: OutsiderAnswer | None = None
        """Answers a press by someone the access policy calls an outsider; a Screen sets it."""
        self.resolving = False
        """Whether a Screen has staged the result that will close this root."""
        self.on_error = config.on_error
        self._actions = _Actions.of(config.middleware)
        if (profiler := config.profiler) is not None:
            self.profiler = profiler
        elif config.scheduler is not None:
            self.profiler = config.scheduler.profiler
        else:
            self.profiler = _NOOP_PROFILER
        self.scheduler = config.scheduler
        self._subscriptions = self.runtime.subscriptions
        subscriptions_ref = weakref.ref(self._subscriptions)

        def collected(_reference: weakref.ReferenceType[Any]) -> None:
            if (subscription_set := subscriptions_ref()) is not None:
                try:
                    subscription_set.close()
                except Exception:
                    logger.exception("failed to release abandoned mount subscriptions")

        message_root_ref = weakref.ref(self, collected)

        def refresh(address: DependencyAddress) -> None:
            if (current := message_root_ref()) is None:
                return
            if current.scheduler is not None:
                current.scheduler.schedule_invalidated(current, address)
            else:
                current._note_unscheduled_change(address)

        self.runtime.on_reactive_invalidate = refresh
        if isinstance(config.expiry, RenewEphemeral) and self.scheduler is None:
            message = "RenewEphemeral requires a scheduler to supervise mount expiry"
            raise TypeError(message)
        self.expiry = config.expiry
        self.status: TextLike | None = None
        """Framework-drawn status appended to the document until the next accepted interaction."""
        self._unscheduled_change: str | None = None
        """What last changed outside this message's interactions and has not been drawn yet."""
        self._unwatch_expiry: Callable[[], None] | None = None
        self._close_reason: CloseReason | None = None
        self._shutdown = Shutdown()
        self._finishing_hooks: list[Callable[[AnyMessageRoot], None]] = []
        self._lifetime = Lifetime(root=self)
        self._shutdown.add_done_callback(self._lifetime.detach)
        # Collects from accepting a finish through the shutdown work that it starts.
        self._shutdown_failures = FailureCollector("message root shutdown failed")
        self._hooks = _LifecycleHooks()
        self._presenter = _Presenter[RenderTargetT](self, binding)

    @property
    def handle(self) -> deliver.EditHandle | None:
        """How this mount can write to its first message right now, if it still can."""
        return self._presenter.publication.first.handle

    @property
    def active_at(self) -> float:
        """When this mount was last sent or accepted a press, by its `clock`."""
        return self._presenter.delivery.active

    @property
    def address(self) -> MessageAddress | None:
        """Where this mount's message is, once it has one. Read `handle` to write to it."""
        return self._presenter.delivery.address

    async def adopt_handle(self, handle: deliver.EditHandle) -> None:
        """Retain newly established edit authority for this mount's existing message.

        Frontends use this after trading temporary delivery credentials for durable ones.
        Adoption shares the render lock with every Discord write, rejects already-stale
        authority, and never replaces permanent authority with a temporary handle.

        The caller is responsible for establishing that ``handle`` addresses this mount's
        first message; :class:`EditHandle` deliberately exposes capability, not coordinates.

        Raises:
            RuntimeError: The mount has already finished.
            StaleHandleError: The supplied handle is already expired.
        """
        async with self._presenter.rendering():
            if self._presenter.delivery.adopt(handle):
                await self._presenter.restore(handle)

    @property
    def pending(self) -> bool:
        """Whether invalidated state still needs presentation; a candidate need not be staged yet."""
        return self._presenter.publication.dirty

    @property
    def observed(self) -> tuple[DependencyAddress, ...]:
        """The reactive fields and external topics read by the adopted component tree.

        Includes addresses that cannot notify this mount. `followed` can also include
        addresses read by a pending render, whose subscriptions are acquired before delivery.
        """
        return self._subscriptions.committed

    @property
    def followed(self) -> tuple[DependencyAddress, ...]:
        """The currently retained reactive and topic subscriptions, for diagnostics.

        These may cover both the committed generation and a staged successor. Topics followed
        separately by the host through its scheduler are not listed here.
        """
        return self._subscriptions.subscribed_addresses

    @property
    def middleware(self) -> tuple[str, ...]:
        """Qualified action-middleware identities in effective execution order."""
        return tuple(
            f"{type(candidate).__module__}.{type(candidate).__qualname__}" for candidate in self._actions.middleware
        )

    @property
    def generation(self) -> int:
        """The generation of the controls last confirmed on the primary message."""
        return self._presenter.publication.generation

    @property
    def delivered(self) -> bool:
        """Whether Discord has shown any generation of this mount, even through a failed send."""
        return self.generation > 0

    def _note_unscheduled_change(self, address: DependencyAddress) -> None:
        """Remember a change made outside this message's interactions while it has no scheduler.

        Such a change only appears once something redraws this message: its own settlement,
        an explicit refresh(), or a press. _report_missed_redraw warns if a press or closure
        finds the change still undrawn, because the user saw stale content until then.
        """
        if self._unscheduled_change is not None or self.handle is None or self.finished:
            return
        origin = current_origin()
        if origin.cause is not None and origin.cause in self._actions.origins:
            return
        if self.runtime.settling:
            return
        self._unscheduled_change = (
            f"{type(address.owner).__name__}.{address.name}" if isinstance(address, CellAddress) else str(address)
        )

    def _report_missed_redraw(self, when: str) -> None:
        source, self._unscheduled_change = self._unscheduled_change, None
        if source is None or not self.runtime.dirty:
            return
        logger.warning(
            "%s was %s while still showing state from before a change outside its own interactions (%s); "
            "enable live_updates, or refresh it after such changes, so the message does not go stale",
            type(self.component).__qualname__,
            when,
            source,
            extra={"squid_unscheduled_change": True},
        )

    @property
    def finished(self) -> bool:
        """Whether this mount has stopped dispatching, by close, timeout or error."""
        return self._shutdown.accepted

    @property
    def ephemeral(self) -> bool:
        """Whether the delivered message is visible only to its recipient; False before delivery."""
        return self._presenter.delivery.ephemeral is True

    @property
    def close_reason(self) -> CloseReason | None:
        """The first accepted closure reason, or None while open.

        Available before the final render and cleanup callbacks. Later closure
        requests and cleanup failures do not change it.
        """
        return self._close_reason

    @property
    def delivered_views(self) -> tuple[AnyMountedView, ...]:
        """Native views for the delivered message and its continuations."""
        return tuple(message.view for message in self._presenter.publication.messages if message.view is not None)

    @property
    def message_ids(self) -> tuple[int, ...]:
        """Discord ids of the messages delivered so far, first message first."""
        return tuple(
            message.message_id for message in self._presenter.publication.messages if message.message_id is not None
        )

    @property
    def plan(self) -> PlanResult | None:
        """The primary plan adopted by this root, if one exists.

        Its scene, report, and metrics can be newer than the message when an edit needs repair.
        """
        return self._presenter.publication.plan

    def snapshot(self) -> MessageRootSnapshot:
        """Describe this mount for a diagnostics surface. See :class:`MessageRootSnapshot`."""
        now = self.clock()
        idle = now - self._presenter.delivery.active
        component = type(self.component)
        publication = self._presenter.publication
        handle_expires_in = None
        handle = publication.first.handle
        if handle is not None and not handle.permanent and handle.expires_at is not None:
            handle_expires_in = max(0.0, (handle.expires_at - self._presenter.delivery.wall_clock()).total_seconds())
        return MessageRootSnapshot(
            id=self.id,
            component=f"{component.__module__}.{component.__qualname__}",
            address=self.address,
            generation=publication.generation,
            pending=publication.dirty,
            finished=self.finished,
            age=now - self._born,
            idle=idle,
            expires_in=None if self.timeout is None else max(0.0, self.timeout - idle),
            lifecycle=publication.status,
            handle_expires_in=handle_expires_in,
            access=self.access,
            handler_keys=tuple(sorted(publication.handlers)),
            suppressed=publication.suppressed,
            scene=None if publication.plan is None else publication.plan.scene,
            report=None if publication.plan is None else publication.plan.report,
            metrics=None if publication.plan is None else publication.plan.metrics,
        )

    def _note_render_commit(self) -> None:
        if not self.runtime.dirty:
            self._unscheduled_change = None
        self._hooks.notify_committed(self)

    @property
    def presentation(self) -> PresentationState:
        return self.runtime.presentation

    @presentation.setter
    def presentation(self, value: PresentationState) -> None:
        self.runtime.presentation = value

    def invalidate(self) -> None:
        self.runtime.invalidate()

    @property
    def localization(self) -> Localization:
        """The catalog used for component reads and planning."""
        return cast(Localization, self.runtime.context[chrome.localization])

    @contextmanager
    def presentation_scope(self) -> Generator[None]:
        """Bind mount-time display values and the locale current at entry.

        An action can change the language, so its redraw enters a fresh scope.
        """
        with ExitStack() as bindings, localization_scope(self.localization):
            for variable, value in self._presentation_values:
                bindings.enter_context(variable.set(value))
            yield

    def localize(self, localization: Localization) -> None:
        """Change the locale used by the next render of this live message root."""
        self.runtime.set_context(chrome.localization, localization)

    def use_palette(self, palette: Palette) -> None:
        """Change the presentation colours used by the next render."""
        if palette == self.palette:
            return
        self.palette = palette
        self.invalidate()

    def reset_cursor(self, key: str | None = None) -> None:
        """Forget one cursor position, or every position when key is omitted."""
        self.presentation.reset_cursor(key)
        self.invalidate()

    # --- Delivery and dispatch -------------------------------------------------------

    async def send(self, message_destination: deliver.MessageDestination) -> deliver.SendResult:
        """Stage and deliver a render, then commit its handlers and visible generation.

        An abandoned destination returns Abandoned. A destination exception discards the
        candidate and propagates, retaining the previous generation. Retrying can repeat the
        remote send if the destination failed after Discord accepted it; destinations own
        any deduplication needed for that case.

        A Delivered result can have no edit handle. Explicit resources may continue settling
        after the initial commit, and later settlement errors can occur after delivery.
        """
        presenter = self._presenter
        component = type(self.component)
        name = f"{component.__module__}.{component.__qualname__}"
        with self.profiler.operation(OperationKind.SEND, name=name, attributes={"message_root_id": self.id}) as profile:
            async with presenter.rendering(profile, destination=message_destination):
                if self.finished:
                    profile.set_result(TraceResult(TraceStatus.ABANDONED, presentation=PresentationStatus.ABANDONED))
                    return deliver.Abandoned()
                # A render staged for a test and never delivered is superseded, not delivered.
                if presenter.publication.pending is not None:
                    with profile.span("supersede"):
                        presenter.publication.supersede()
                # Component on_load and atomic resources settle first. Visible resources
                # deliberately make this the pending paint and settle after it commits.
                candidate = await presenter.stage_loaded(profile=profile)
                presented = await presenter.present_live(candidate, _Send(message_destination), profile=profile)
                if presented.sent is None:
                    profile.set_result(TraceResult(TraceStatus.ABANDONED, presentation=PresentationStatus.ABANDONED))
                    return deliver.Abandoned()
                profile.set_result(TraceResult(TraceStatus.COMPLETED, presentation=PresentationStatus.WRITTEN))
                settled = all(not binding.pending for binding in candidate.tree.async_bindings)
                return deliver.Delivered(presented.sent, settled=settled)

    def _watch_expiry(self) -> None:
        if self._unwatch_expiry is None and self.scheduler is not None:
            self._unwatch_expiry = self.scheduler.watch(self)

    async def dispatch(
        self,
        key: str,
        interaction: discord.Interaction,
        values: _SelectionValues = None,
        *,
        generation: int | None = None,
        resumed: bool = False,
    ) -> None:
        """Dispatch a control press. An approved challenge repeats all admission checks."""
        self._report_missed_redraw("pressed")
        await _PressDispatch(self, interaction, key, generation, selection=values, resumed=resumed)()

    async def dispatch_unmatched(self, interaction: discord.Interaction, generation: int | None, control: str) -> bool:
        """Dispatch a press on this root's control that no registered view matched.

        Its view was replaced while the press was in flight. Dispatched at the generation in
        its id, the press is refused by exclusive actions and run by rebasing ones.

        Returns False, dispatching nothing, when the control cannot be identified: a digested
        key the current draw no longer holds, or an entity select, whose values only its view
        can resolve.
        """
        data = cast(Mapping[str, Any], interaction.data or {})
        match data.get("component_type"):
            case discord.ComponentType.button.value | OverflowItem.COMPONENT_TYPE:
                values: list[str] | None = None
            case discord.ComponentType.select.value:
                values = list(data.get("values", ()))
            case _:
                return False
        key = control
        if control.startswith("#"):
            custom_id = data.get("custom_id")
            handlers = self._presenter.publication.handlers
            key = next((key for key in handlers if control_id(self.id, generation, key) == custom_id), None)
            if key is None:
                return False
        try:
            await self.dispatch(key, interaction, values, generation=generation)
        except Exception as error:
            # What a view's on_error would have done had the view still been there.
            await self._dispatch_failed(interaction, error, "unmatched")
        return True

    async def _dispatch_failed(self, interaction: discord.Interaction, error: Exception, source: str) -> None:
        """Report an error that escaped a dispatch, such as a failed redraw, and answer the press."""
        async with watch_acknowledgement(interaction):
            await self.handle_error(interaction, error, source)

    async def _dispatch_screen_result(
        self, interaction: discord.Interaction, callback: Callable[[ActionEvent[Request[Any]]], Awaitable[None]]
    ) -> bool:
        """Dispatch a child result, or another interaction's action, as a fresh serialized action.

        Call outside any transaction, such as after the child's action commits. False means
        the callback did not commit successfully.
        """
        if current_transaction() is not None:
            message = "screen results must run after the child action commits"
            raise RuntimeError(message)
        dispatch = _ScreenResultDispatch(self, interaction, callback)
        await dispatch()
        return dispatch.accepted and dispatch.profile.action is ActionStatus.HANDLED

    async def dispatch_submit(
        self,
        key: str,
        interaction: discord.Interaction,
        spec: FormSpec,
        values: Mapping[str, object],
        handler: SubmitHandler,
        *,
        mode: ActionMode = ActionMode.EXCLUSIVE,
        generation: int | None = None,
        label: TextLike = "",
        record: HistoryRecorder | None = None,
        unavailable: TextLike | None = None,
    ) -> None:
        """Route a modal submission through the same stale, action-policy, access, and flush funnel.

        Under `REBASE` this resolves the newest render-declared binding for `key`, the way a
        stale click does -- but only when that binding parses the same field keys, since a
        schema that has since changed shape cannot read what the reader actually typed. A form
        presented ad hoc from a handler has no render-time binding, and a trigger the newest
        render dropped has no newer one; both run what the reader submitted, because
        discarding a filled-in form is the worse of the two surprises. Supplying `unavailable`
        instead rejects a rebased submission whose current binding is missing or incompatible.
        """
        binding = _SubmitBinding(key, handler, mode, label=label, record=record, spec=spec, unavailable=unavailable)
        await _SubmitDispatch(self, interaction, key, generation, binding, values)()

    async def finish_via(
        self, interaction: discord.Interaction, *, wait: bool = True, reason: CloseReason = CloseReason.CLOSED
    ) -> None:
        """Finish through this interaction, optionally waiting for cleanup and callbacks."""
        await self._finish(interaction=interaction, reason=reason, wait=wait)

    async def schedule(self) -> None:
        """Ask for an out-of-band re-render (background state change, not an interaction).

        Shows the newest state at the next opportunity rather than this instant: a scheduler
        coalesces requests, and a mount with no live `handle` — an ephemeral message nobody
        has clicked lately — keeps the render in `pending` until someone clicks it again.
        """
        if self.scheduler is not None:
            self.scheduler.schedule(self)
            return
        await self.refresh()

    async def refresh(
        self,
        interaction: discord.Interaction | None = None,
        *,
        links: Sequence[TraceLink] = (),
        reuse_committed: bool = False,
    ) -> PresentationStatus:
        """Present pending state through an interaction, or render using the standing handle.

        With an interaction, unchanged state is only acknowledged and delivery can fall back
        to the standing handle. Without one, refresh renders immediately when edit authority
        is usable. Missing authority leaves the root pending and returns ABANDONED.

        A scheduler passes `reuse_committed=True`: its refresh answers an invalidation, so
        components that the invalidation left valid keep their committed render.
        """
        if interaction is not None:
            return await self._presenter.flush(interaction)
        return await self._presenter.refresh(links=links, reuse_committed=reuse_committed)

    def on_presented(self, callback: PresentedHook) -> None:
        """Synchronously observe future generations after delivery and commit succeed.

        The callback runs under the render lock and must not await or call an operation that
        acquires it. Schedule asynchronous follow-up through an owned supervisor or a queue.
        """
        if not self._hooks.finish_fired:
            self._hooks.presented.append(callback)

    def on_committed(self, callback: CommittedHook) -> None:
        """Synchronously observe application commits, including suppressed presentations.

        The callback runs under the render lock and must not await or call an operation that
        acquires it. Schedule asynchronous follow-up through an owned supervisor or a queue.
        """
        if not self._hooks.finish_fired:
            self._hooks.committed.append(callback)

    def on_finish(self, callback: FinishHook) -> None:
        """Run a callback after service cleanup, before shutdown completes.

        Callbacks run in registration order. Their failures join the shutdown
        result. Registration stops when callbacks start. A callback may request
        another closure with ``wait=False`` but cannot await its own panel.
        """
        if not self._hooks.finish_fired:
            self._hooks.finish.append(callback)

    async def finish(
        self,
        *,
        disable: bool = True,
        retain_routed: bool = False,
        wait: bool = True,
        reason: CloseReason = CloseReason.CLOSED,
    ) -> None:
        """Stop accepting interactions and finish this panel's owned work.

        By default, wait for service cleanup and finish callbacks and raise any collected
        failures. With ``wait=False``, return once closure is accepted; the host continues
        shutdown. Repeated calls observe the same operation and its first accepted options.

        Cancellation before acceptance leaves the panel unchanged. After acceptance,
        cancelling this caller only stops its wait. Use ``wait()`` to observe completion
        later, including failures. Stateless routes may remain usable with ``retain_routed``.

        Inside an action transaction, use ``event.finish_on_success()`` for the current
        panel or ``event.on_success(other_panel.finish)`` for another. Immediate closure
        is rejected there because a later rollback could not reopen the panel.
        """
        await self._finish(disable=disable, retain_routed=retain_routed, reason=reason, wait=wait)

    async def wait(self) -> None:
        """Wait for accepted shutdown, including cleanup and callbacks, without initiating it.

        Concurrent and later callers receive the same terminal result. Cancelling a
        waiter leaves shutdown running under the host. Service and callback tasks cannot
        await a shutdown that requires their own completion.
        """
        self._check_shutdown_wait()
        await self._shutdown.wait()

    def _on_finishing(self, callback: Callable[[AnyMessageRoot], None]) -> None:
        if callback not in self._finishing_hooks:
            self._finishing_hooks.append(callback)

    def _check_shutdown_wait(self) -> None:
        self.runtime.check_service_wait()
        self._shutdown.check_wait()
        for child in self._lifetime.roots():
            child.runtime.check_service_wait()
            child._shutdown.check_wait()

    async def dismiss(self, *, wait: bool = True, reason: CloseReason = CloseReason.CLOSED) -> None:
        """Delete the message and finish its owned work, optionally awaiting completion."""
        await self._finish(delete=True, reason=reason, wait=wait)

    async def _finish(
        self,
        *,
        wait: bool,
        disable: bool = True,
        retain_routed: bool = False,
        interaction: discord.Interaction | None = None,
        delete: bool = False,
        reason: CloseReason = CloseReason.CLOSED,
    ) -> None:
        if current_transaction() is not None:
            message = (
                "immediate panel closure is unavailable inside a transaction; use event.finish_on_success() "
                "for this panel or event.on_success(...) for another target"
            )
            raise RuntimeError(message)
        async with self._presenter.lock:
            self._accept_finish_locked(
                disable=disable, retain_routed=retain_routed, interaction=interaction, delete=delete, reason=reason
            )

        if wait:
            await self.wait()

    async def _hand_over(self, message_id: int, write: Callable[[], Awaitable[None]]) -> None:
        """Let `write` show another screen in one of this root's messages, then close.

        Holding the render lock keeps this root from drawing over its successor. Its other
        messages are deleted. If the write fails, the root stays as it was.
        """
        async with self._presenter.lock:
            await write()
            self._presenter.publication.release(message_id)
            self._accept_finish_locked(delete=True, reason=CloseReason.REPLACED)

    def _accept_finish_locked(
        self,
        *,
        disable: bool = True,
        retain_routed: bool = False,
        interaction: discord.Interaction | None = None,
        delete: bool = False,
        reason: CloseReason = CloseReason.CLOSED,
    ) -> None:
        if self.finished:
            return
        self._report_missed_redraw("closed")
        candidate: _Candidate[RenderTargetT] | None = None

        async def work() -> None:
            await self._finish_work(disable, interaction, delete, candidate)

        # Registration, logical closure and the terminal snapshot contain no checkpoint.
        # Even immediate low-level closure captures the caller's current render state.
        self._shutdown.start(self.config.execution_host, work)
        self._close_reason = reason
        if not delete and disable and (self.handle is not None or interaction is not None):
            with self._shutdown_failures:
                candidate = self._presenter.stage_terminal(retain_routed=retain_routed)
        # Session callbacks are one-shot. Keeping a bound method here would
        # retain its entire session manager through a finished root.
        callbacks, self._finishing_hooks = self._finishing_hooks, []
        for callback in callbacks:
            with self._shutdown_failures:
                callback(self)

    async def _finish_work(
        self,
        disable: bool,
        interaction: discord.Interaction | None,
        delete: bool,
        candidate: _Candidate[RenderTargetT] | None,
    ) -> None:
        failures = self._shutdown_failures
        try:
            with failures:
                await Lifetime.finish_roots(
                    self._lifetime.start_close(), reason=CloseReason.PARENT_CLOSED, disable=disable
                )
            with failures:
                async with self._presenter.lock:
                    await self._presenter.delivery.present_terminal(candidate, delete=delete, interaction=interaction)
        finally:
            if candidate is not None and not candidate.settled:
                with failures:
                    self._presenter.publication.discard(candidate)
        with failures:
            self._teardown()
        with failures:
            await self.runtime.wait_services()
        with failures:
            await self._hooks.run_finish(self)
        failures.raise_group()

    def _teardown(self) -> None:
        """Stop the live view and unmount the committed tree, once."""
        cleanup: list[Callable[[], object]] = []
        if self._unwatch_expiry is not None:
            cleanup.append(self._unwatch_expiry)
            self._unwatch_expiry = None
        cleanup.append(self._presenter.delivery.close)
        cleanup.append(self.runtime.finish)
        failures = FailureCollector("message root teardown failed")
        for callback in cleanup:
            with failures:
                callback()
        failures.raise_group()

    async def _service_failed(self, error: Exception) -> None:
        """Finish the message root when one of its services fails."""
        logger.error("owned service failed for mount %s", self.id, exc_info=error)
        await self.finish(wait=False, reason=CloseReason.FAILURE)

    async def handle_timeout(self) -> None:
        await self.finish(disable=True, retain_routed=self.retain_routed_on_timeout, reason=CloseReason.TIMEOUT)

    async def handle_error(self, interaction: discord.Interaction, error: Exception, source: str) -> None:
        if isinstance(error, UnsolvableLayoutError | LayoutSearchExhaustedError):
            error.context["screen"] = f"{type(self.component).__module__}.{type(self.component).__qualname__}"
            error.context.setdefault("action", source)
        if self.finished:
            # An in-flight action can fail after its owner closes. Resolving another
            # scoped Request would revive closed authority and mask the original error.
            logger.error("component error after closure in %s", source, exc_info=error)
            return
        try:
            request = await _resolve_request(interaction, root=self)
        except DiscordUIRuntimeMissing:
            request = None
        if request is not None:
            await request.runtime.handle_request_error(request, error, source)
        elif self.on_error is not None:
            await self.on_error(interaction, error, source)
        else:
            logger.error("unhandled component error in %s", source, exc_info=error)
