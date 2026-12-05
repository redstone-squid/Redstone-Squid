"""Bind a live component tree to one Discord message and dispatch its local actions.

MessageRoot is the Discord frontend for ComponentRuntime and owns its public API and
lifecycle: configuration, refresh, closure, and cleanup. Its presenter
(`messages/presenter.py`) loads, plans, draws, and delivers candidates, committing each
only after Discord shows it. Each interaction becomes a dispatch object
(`messages/dispatch.py`) that runs access checks, action policy, guards, and the handler
transaction, then presents the result through the presenter.
"""

import logging
import secrets
import weakref
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from dataclasses import field as dataclass_field
from typing import TYPE_CHECKING, Any, Unpack, cast, overload

import discord
from squid_reactivity import CellAddress, Subscriptions
from squid_reactivity.topics import DependencyAddress
from squid_reactivity.transactions import current_causality, current_transaction
from squid_ui.chrome import CHROME_CONTEXT, LOCALIZATION_CONTEXT, localize_chrome
from squid_ui.content.text import Localization, TextLike
from squid_ui.errors import LayoutSearchExhaustedError, UnsolvableLayoutError
from squid_ui.ext.discord import delivery as deliver
from squid_ui.ext.discord._shutdown import Shutdown
from squid_ui.ext.discord.access import AccessPolicy, Owner
from squid_ui.ext.discord.actions import ActionResponder
from squid_ui.ext.discord.adapter import require_discord_py_target
from squid_ui.ext.discord.capabilities import DiscordAdapterCapability
from squid_ui.ext.discord.lifetime import CloseReason, Lifetime
from squid_ui.ext.discord.messages.attachments import files_for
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
    _EventOrigin,
    _PressDispatch,
    _ScreenResultDispatch,
    _SubmitDispatch,
)
from squid_ui.ext.discord.messages.presenter import _DiscordBinding, _Presenter
from squid_ui.ext.discord.messages.wiring import _SelectionValues
from squid_ui.ext.discord.rendering.cache import RenderProgramCache
from squid_ui.ext.discord.target_types import ComponentsV2Target, DiscordPy27Adapter, DiscordPyAdapter, DiscordTarget
from squid_ui.interactions import ActionEvent, ActionMode
from squid_ui.interactions.forms import FormSpec, SubmitHandler
from squid_ui.interactions.guards import GuardLedger
from squid_ui.palette import Palette
from squid_ui.planning.pagination.navigation import NAV_FACTORY_CONTEXT, default_nav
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
from squid_ui.runtime.histories import History
from squid_ui.runtime.owner import ComponentRuntime

if TYPE_CHECKING:
    from squid_ui.ext.discord.request import Request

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
        errors: list[Exception] = []
        for hook in tuple(self.finish):
            try:
                await hook(message_root)
            except Exception as error:
                errors.append(error)
        if errors:
            message = "finish callbacks failed"
            raise ExceptionGroup(message, errors)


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
        chrome = config.chrome
        localization = config.localization
        nav = config.nav
        scheduler = config.scheduler
        expiry = config.expiry
        clock = config.clock
        acknowledgement_timeout = config.acknowledgement_timeout
        target = config.target
        self.config = config
        """What this mount was configured with, for a replacement that should match it."""
        self.id = secrets.token_urlsafe(6)
        self.component = cast(Component[RenderTargetT, Any], component)
        self.clock = clock
        self._born = self.clock()  # Diagnostics only; the presenter keeps the idle clock.
        self.localization = localization
        self.palette = config.palette
        self.chrome = localize_chrome(chrome, localization)
        self.nav = nav if nav is not None else default_nav
        self.runtime = ComponentRuntime(
            component,
            on_invalidate=lambda: self._presenter.mark_dirty(),
            execution_host=config.execution_host,
            on_service_error=self._service_failed,
            context={
                CHROME_CONTEXT: self.chrome,
                LOCALIZATION_CONTEXT: localization,
                NAV_FACTORY_CONTEXT: self.nav,
            },
        )
        if not 0 < acknowledgement_timeout < 3:
            message = "a mount acknowledgement timeout must be greater than zero and below Discord's 3-second limit"
            raise ValueError(message)
        self.acknowledgement_timeout = acknowledgement_timeout
        self.pending_after = config.pending_after
        """How long an action carrying `BusySpec` may run before its interim paint appears."""
        self.guards = GuardLedger(now=clock)
        """Where stateful guards keep their counts; it lives and dies with this mount."""
        self.challenge = config.challenge
        """Who shows a guard's challenge and runs the press the actor approves, if anyone."""
        self.target = target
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
        self.on_error = config.on_error
        self._actions = _Actions.of(config.middleware)
        if (profiler := config.profiler) is not None:
            self.profiler = profiler
        elif scheduler is not None:
            self.profiler = scheduler.profiler
        else:
            self.profiler = _NOOP_PROFILER
        self._owns_render_cache = (render_cache := config.render_cache) is None
        self.render_cache = render_cache if render_cache is not None else RenderProgramCache()
        self.scheduler = scheduler
        subscriptions_ref: weakref.ReferenceType[Subscriptions] | None = None

        def collected(_reference: weakref.ReferenceType[Any]) -> None:
            if subscriptions_ref is not None and (subscription_set := subscriptions_ref()) is not None:
                subscription_set.close()

        message_root_ref = weakref.ref(self, collected)

        def refresh(address: DependencyAddress) -> None:
            if (current := message_root_ref()) is None:
                if subscriptions_ref is not None and (subscription_set := subscriptions_ref()) is not None:
                    subscription_set.close()
                return
            if current.scheduler is not None:
                current.scheduler.schedule_invalidated(current, address)
            else:
                current._note_unscheduled_change(address)

        self.runtime.on_reactive_invalidate = refresh
        self._subscriptions = self.runtime.subscriptions
        subscriptions_ref = weakref.ref(self._subscriptions)
        if isinstance(expiry, RenewEphemeral) and scheduler is None:
            message = "RenewEphemeral requires a scheduler to supervise mount expiry"
            raise TypeError(message)
        self.expiry = expiry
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
        self._acceptance_errors: list[Exception] = []
        self._hooks = _LifecycleHooks()
        self._presenter = _Presenter[RenderTargetT](
            self,
            binding,
            active=self._born,
            committed=self._note_render_commit,
            presented=lambda: self._hooks.notify_presented(self),
        )
        # What the committed generation read, what its single staged successor read, and what
        # this mount managed to subscribe to are three different things. A mount with no bus
        # still knows what it is looking at, which lets its own writes repaint it. A follow is
        # acquired at stage time because a write landing between the read and subscription is
        # lost, but only a delivered render may retire one.

    @property
    def handle(self) -> deliver.EditHandle | None:
        """How this mount can write to its first message right now, if it still can."""
        return self._presenter.publication.first.handle

    @property
    def address(self) -> MessageAddress | None:
        """Where this mount's message is, once it has one. Read `handle` to write to it."""
        return self._presenter.address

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
        await self._presenter.adopt(handle)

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
        return self._presenter.publication.generation > 0

    def _note_unscheduled_change(self, address: DependencyAddress) -> None:
        """Remember a change made outside this message's interactions while it has no scheduler.

        Such a change only appears once something redraws this message: its own settlement,
        an explicit refresh(), or a press. _report_missed_redraw warns if a press or closure
        finds the change still undrawn, because the user saw stale content until then.
        """
        if self._unscheduled_change is not None or self.handle is None or self.finished:
            return
        origin = current_causality()
        if origin is not None and origin.cause in self._actions.origins:
            return
        if self._presenter.settling:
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
        return self._presenter.ephemeral is True

    @property
    def close_reason(self) -> CloseReason | None:
        """The first accepted closure reason, or None while open.

        Available before the final render and cleanup callbacks. Later closure
        requests and cleanup failures do not change it.
        """
        return self._close_reason

    @property
    def plan(self) -> PlanResult | None:
        """The primary plan adopted by this root, if one exists.

        Its scene, report, and metrics can be newer than the message when an edit needs repair.
        """
        return self._presenter.publication.plan

    def snapshot(self) -> MessageRootSnapshot:
        """Describe this mount for a diagnostics surface. See :class:`MessageRootSnapshot`."""
        now = self.clock()
        idle = now - self._presenter.active
        component = type(self.component)
        publication = self._presenter.publication
        handle_expires_in = None
        handle = publication.first.handle
        if handle is not None and not handle.permanent and handle.expires_at is not None:
            handle_expires_in = max(0.0, (handle.expires_at - self._presenter.wall_clock()).total_seconds())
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
            render_cache=self.render_cache.snapshot(),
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

    def localize(self, localization: Localization) -> None:
        """Change the locale used by the next render of this live message root."""
        self.localization = localization
        self.chrome = localize_chrome(self.config.chrome, localization)
        self.runtime.set_context(CHROME_CONTEXT, self.chrome)
        self.runtime.set_context(LOCALIZATION_CONTEXT, localization)
        self.invalidate()

    def use_palette(self, palette: Palette) -> None:
        """Change the presentation colours used by the next render."""
        if palette == self.palette:
            return
        self.palette = palette
        self.invalidate()

    def reset_cursor(self, key: str | None = None) -> None:
        """Forget one cursor position, or every position when key is omitted."""
        if key is None:
            self.presentation.reset_cursor()
        else:
            self.presentation.reset_cursor(key)
        self.invalidate()

    def attachment_files(self) -> list[discord.File]:
        """Materialize a fresh Discord file set from the current declarative assets.

        A staged render's assets win, so files fetched alongside a staged view belong to
        that render rather than to the generation it will replace.
        """
        publication = self._presenter.publication
        return files_for(publication.pending.assets if publication.pending is not None else publication.assets)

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
            async with presenter.rendering(profile):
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
                # The idle timeout counts from delivery, and the commit gives the view its timeout.
                presenter.touch()
                presented = await presenter.present(candidate, destination=message_destination, profile=profile)
                if presented.sent is None:
                    profile.set_result(TraceResult(TraceStatus.ABANDONED, presentation=PresentationStatus.ABANDONED))
                    return deliver.Abandoned()
                if self._unwatch_expiry is None and self.scheduler is not None:
                    self._unwatch_expiry = self.scheduler.watch(self)
                await presenter.settle_visible(candidate, profile=profile)
                profile.set_result(TraceResult(TraceStatus.COMPLETED, presentation=PresentationStatus.WRITTEN))
                settled = all(not binding.pending for binding in candidate.tree.async_bindings)
                return deliver.Delivered(presented.sent, settled=settled)

    async def dispatch(
        self,
        key: str,
        interaction: discord.Interaction,
        values: _SelectionValues = None,
        *,
        generation: int | None = None,
        resumed: bool = False,
    ) -> None:
        """The funnel: finished check -> access policy -> guard -> handler -> flush.

        `resumed` says an approved challenge started this press, which then re-enters here
        from the top so every stage runs again against current truth.
        """
        self._report_missed_redraw("pressed")
        await _PressDispatch(
            self, self._presenter, self._actions, interaction, key, generation, selection=values, resumed=resumed
        )()

    async def _dispatch_screen_result(
        self, interaction: discord.Interaction, callback: Callable[[ActionEvent[Request[Any]]], Awaitable[None]]
    ) -> bool:
        """Dispatch a child result as a fresh serialized action on this parent.

        Call after the child's transaction and action lock end. False means the callback
        did not commit successfully.
        """
        if current_transaction() is not None:
            message = "screen results must run after the child action commits"
            raise RuntimeError(message)
        dispatch = _ScreenResultDispatch(self, self._presenter, self._actions, interaction, callback)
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
        record: History | None = None,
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
        await _SubmitDispatch(self, self._presenter, self._actions, interaction, key, generation, binding, values)()

    async def finish_via(
        self, interaction: discord.Interaction, *, wait: bool = True, reason: CloseReason = CloseReason.CLOSED
    ) -> None:
        """Finish through this interaction, optionally waiting for cleanup and callbacks."""
        await self._accept_finish(interaction=interaction, reason=reason)
        if wait:
            await self.wait()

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
        self._hooks.presented.append(callback)

    def on_committed(self, callback: CommittedHook) -> None:
        """Synchronously observe application commits, including suppressed presentations.

        The callback runs under the render lock and must not await or call an operation that
        acquires it. Schedule asynchronous follow-up through an owned supervisor or a queue.
        """
        self._hooks.committed.append(callback)

    def on_finish(self, callback: FinishHook) -> None:
        """Run a callback after service cleanup, before shutdown completes.

        All callbacks are attempted, in registration order. Their failures join the
        shutdown result. A callback may request another closure with ``wait=False``;
        awaiting its own panel's completion raises instead of waiting for itself.
        """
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
        await self._accept_finish(disable=disable, retain_routed=retain_routed, reason=reason)
        if wait:
            await self.wait()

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
        await self._accept_finish(delete=True, reason=reason)
        if wait:
            await self.wait()

    async def _accept_finish(
        self,
        *,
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
            await self._finish_work(disable, retain_routed, interaction, delete, candidate)

        # Registration, logical closure and the terminal snapshot contain no checkpoint.
        # Even immediate low-level closure captures the caller's current render state.
        self._shutdown.start(self.config.execution_host, work)
        self._close_reason = reason
        if not delete and disable and (self.handle is not None or interaction is not None):
            try:
                candidate = self._presenter.stage_terminal()
            except Exception as error:
                self._acceptance_errors.append(error)
        for callback in self._finishing_hooks:
            try:
                callback(self)
            except Exception as error:
                self._acceptance_errors.append(error)

    async def _finish_work(
        self,
        disable: bool,
        retain_routed: bool,
        interaction: discord.Interaction | None,
        delete: bool,
        candidate: _Candidate[RenderTargetT] | None,
    ) -> None:
        errors = self._acceptance_errors
        try:
            try:
                await self._lifetime.close_children(reason=CloseReason.PARENT_CLOSED, disable=disable)
            except Exception as error:
                errors.append(error)
            await self._presenter.present_terminal(
                candidate, delete=delete, retain_routed=retain_routed, interaction=interaction
            )
        except Exception as error:
            errors.append(error)
        finally:
            if candidate is not None and not candidate.settled:
                self._presenter.publication.discard(candidate)
        try:
            self._teardown()
        except Exception as error:
            errors.append(error)
        try:
            await self.runtime.wait_services()
        except Exception as error:
            errors.append(error)
        try:
            await self._hooks.run_finish(self)
        except Exception as error:
            errors.append(error)
        if errors:
            message = "message root shutdown failed"
            raise ExceptionGroup(message, errors)

    def _teardown(self) -> None:
        """Stop the live view and unmount the committed tree, once."""
        cleanup: list[Callable[[], object]] = []
        if self._unwatch_expiry is not None:
            cleanup.append(self._unwatch_expiry)
            self._unwatch_expiry = None
        cleanup.append(self._presenter.stop)
        cleanup.extend((self._subscriptions.close, self.runtime.finish))
        if self._owns_render_cache:
            cleanup.append(self.render_cache.clear)
        errors: list[Exception] = []
        for callback in cleanup:
            try:
                callback()
            except Exception as error:
                errors.append(error)
        if errors:
            message = "message root teardown failed"
            raise ExceptionGroup(message, errors)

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
        # Runtime constructs message roots, so this callback must import it after initialization.
        from squid_ui.ext.discord.runtime import DiscordUIRuntime, DiscordUIRuntimeMissing

        try:
            host = DiscordUIRuntime.of(interaction)
        except DiscordUIRuntimeMissing:
            host = None
        if host is not None:
            origin = await _EventOrigin.of(self, ActionResponder(interaction, self))
            await host._handle_component_error(origin.press(None), error, source)
            return
        if self.on_error is not None:
            await self.on_error(interaction, error, source)
            return
        logger.error("unhandled component error in %s", source, exc_info=error)


def owner_message_root(
    component: Component[ComponentsV2Target, Request[Any, Any]],
    user_id: int,
    **options: Unpack[MessageRootBehaviorOptions],
) -> MessageRoot:
    """Construct a V2 mount whose controls belong to one Discord user."""
    return MessageRoot(component, access=Owner(user_id), **options)
