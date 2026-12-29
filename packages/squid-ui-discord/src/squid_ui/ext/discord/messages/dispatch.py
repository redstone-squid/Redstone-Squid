"""Carry one Discord interaction through a message root's dispatch funnel.

A press, selection, modal submission, or child-screen result each becomes one `_Dispatch`:
access, stale-control policy, the action lock, guard admission, then the handler's
transaction and middleware, and finally the presentation of its result. The variants
differ in how they route to a binding, build their event, and run the handler.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable, Generator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, replace
from dataclasses import field as dataclass_field
from typing import TYPE_CHECKING, Any, cast, override

import anyio

import discord
from squid_reactivity.resources import abandon_superseded_loads
from squid_reactivity.transactions import (
    ActorRef,
    CausalRef,
    Transaction,
    TransactionContext,
    readonly_transaction,
    transaction,
)
from squid_ui.content.text import TextLike
from squid_ui.errors import FailureCollector, LayoutInvariantError, LayoutSearchExhaustedError, UnsolvableLayoutError
from squid_ui.ext.discord import delivery as deliver
from squid_ui.ext.discord.access import Allowed, Denied, Outsider, OutsiderPress
from squid_ui.ext.discord.acknowledgement import watch_acknowledgement, would_wait
from squid_ui.ext.discord.actions import ActionResponder
from squid_ui.ext.discord.lifetime import DiscordUIRuntimeMissing
from squid_ui.ext.discord.messages.candidates import _BusyPaint, _DispatchProfile, _RenewalBinding, _SubmitBinding
from squid_ui.ext.discord.messages.contracts import ChallengeRequest
from squid_ui.ext.discord.messages.publication import _ControlDisposition
from squid_ui.ext.discord.messages.reconciliation import _acknowledge
from squid_ui.ext.discord.messages.wiring import _accepts_input, _EntityValues, _SelectionValues
from squid_ui.ext.discord.request import Request, _resolve_request
from squid_ui.interactions import (
    ActionBinding,
    ActionEvent,
    ActionMiddleware,
    ActionMode,
    ActionProceed,
    ActionRequest,
    Actor,
    BusySpec,
    EntitySelectionEvent,
    InteractionKind,
    InvalidSubmitEvent,
    PressEvent,
    SelectionEvent,
    SubmitEvent,
)
from squid_ui.interactions.forms import FormField, FormResult, FormSpec, FormValidationMode
from squid_ui.interactions.guards import Challenge
from squid_ui.interactions.scope import InteractionScope
from squid_ui.paths import ROOT
from squid_ui.planning.interaction_handlers import RouteSelection
from squid_ui.profiling import (
    ActionStatus,
    AttributeValue,
    DispatchDisposition,
    DispatchResult,
    GenerationDecision,
    OperationKind,
    OperationRecorder,
    PresentationStatus,
    TraceResult,
    TraceStatus,
)

if TYPE_CHECKING:
    from squid_ui.ext.discord.messages.root import AnyMessageRoot

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class _Actions:
    """A root's action serialization: its lock, its frozen middleware, and running causes."""

    middleware: tuple[ActionMiddleware, ...]
    lock: asyncio.Lock = dataclass_field(default_factory=asyncio.Lock)
    origins: set[CausalRef] = dataclass_field(default_factory=set)
    """Causes of running actions, whose own writes are not changes from outside the root."""

    @classmethod
    def of(cls, middleware: Sequence[ActionMiddleware]) -> _Actions:
        """Freeze middleware while treating the same installed instance as idempotent."""
        unique: list[ActionMiddleware] = []
        for candidate in middleware:
            if not any(existing is candidate for existing in unique):
                unique.append(candidate)
        return cls(tuple(unique))

    async def run(self, request: ActionRequest, endpoint: ActionProceed, operation: OperationRecorder) -> bool:
        """Run `endpoint` inside the middleware, first-listed outermost; False if it never ran."""
        handled = False
        action_attributes = {"transaction_id": str(request.context.transaction_id)}

        async def invoke(index: int) -> None:
            nonlocal handled
            if index == len(self.middleware):
                handled = True
                with operation.span("handler", attributes=action_attributes):
                    await endpoint()
                return

            active = True
            called = False

            async def proceed() -> None:
                nonlocal called
                if not active:
                    message = "action middleware proceed() is only valid during dispatch()"
                    raise RuntimeError(message)
                if called:
                    message = "action middleware proceed() may only be called once"
                    raise RuntimeError(message)
                called = True
                await invoke(index + 1)

            try:
                middleware = self.middleware[index]
                provenance = f"{type(middleware).__module__}.{type(middleware).__qualname__}"
                with operation.span(f"middleware:{provenance}", attributes=action_attributes):
                    await middleware.dispatch(request, proceed)
            finally:
                active = False

        await invoke(0)
        return handled


@dataclass(frozen=True, slots=True)
class _EventOrigin:
    """What every event from one interaction shares: the actor, its responder, and its Request."""

    actor: Actor
    responder: ActionResponder
    locale: str | None
    context: object

    @classmethod
    async def of(cls, root: AnyMessageRoot, responder: ActionResponder) -> _EventOrigin:
        interaction = responder.interaction
        try:
            context = await _resolve_request(interaction, root=root)
        except DiscordUIRuntimeMissing:
            context = None
        actor = Actor(str(interaction.user.id), getattr(interaction.user, "display_name", None))
        return cls(actor, responder, root.localization.locale, context)

    def press(self, selection: _SelectionValues) -> ActionEvent:
        """The press or selection event for `selection`."""
        metadata = {"frontend": "discord"}
        if selection is None:
            return PressEvent(self.actor, self.responder, self.locale, metadata, context=self.context)
        if isinstance(selection, _EntityValues):
            return EntitySelectionEvent(
                self.actor, self.responder, self.locale, metadata, selection.refs, context=self.context
            )
        return SelectionEvent(self.actor, self.responder, self.locale, metadata, tuple(selection), context=self.context)

    def submit(self, evaluation: FormResult, retry: Callable[[], Awaitable[None]] | None = None) -> SubmitEvent:
        """The submission event; with `retry`, the invalid-submission event that can reopen the form."""
        metadata = {"frontend": "discord"}
        fields = (evaluation.values, evaluation.attempted, evaluation.errors, evaluation.changes)
        if retry is None:
            return SubmitEvent(self.actor, self.responder, self.locale, metadata, *fields, context=self.context)
        return InvalidSubmitEvent(
            self.actor, self.responder, self.locale, metadata, *fields, _retry=retry, context=self.context
        )


class _Dispatch:
    """One interaction's trip through a root's funnel, from access check to presentation.

    Subclasses route to a binding and run it. `__call__` owns the profiler operation and
    its cancellation and failure results; `dispatch_binding` owns the action lock, stale
    policy, rebasing, and guard admission shared by every kind.
    """

    kind = InteractionKind.PRESS
    approved: ActionBinding | None = None
    approvals: tuple[Challenge, ...] = ()
    control_message: int | None = None
    """The message the control came from, when its generation is checked per message."""

    def __init__(
        self,
        root: AnyMessageRoot,
        interaction: discord.Interaction,
        key: str,
        generation: int | None,
        *,
        selection: _SelectionValues = None,
        resumed: bool = False,
    ) -> None:
        self.root = root
        self.presenter = root._presenter
        self.actions = root._actions
        self.interaction = interaction
        # A grouped action has a visible menu key and its own dispatch key.
        self.control_key = key
        self.key = key
        self.generation = generation
        """The generation the control carried, or None when no particular render was seen."""
        self.selection = selection
        self.resumed = resumed
        self.profile: _DispatchProfile
        self._locked = False

    def live_generation(self) -> int:
        """The generation this interaction is compared against."""
        return self.presenter.publication.generation

    async def route(self) -> None:
        """Find this interaction's binding and hand it to `dispatch_binding`."""
        raise NotImplementedError

    async def run(self, binding: ActionBinding) -> None:
        """Run an admitted binding's handler and present its result. The action lock is held."""
        raise NotImplementedError

    def rebase(self, binding: ActionBinding) -> ActionBinding | None:
        """The newest binding a `REBASE` action should run instead, or None if it is stale."""
        return binding

    async def __call__(self) -> None:
        attributes: dict[str, AttributeValue] = {
            "kind": self.kind.value,
            "message_root_id": self.root.id,
            "resumed": self.resumed,
            "actor": self.interaction.user.id,
        }
        with (
            self.root.presentation_scope(),
            self.root.profiler.operation(OperationKind.DISPATCH, name=self.key, attributes=attributes) as operation,
        ):
            self.profile = _DispatchProfile(
                operation,
                self.interaction,
                GenerationDecision(self.generation, self.live_generation()),
                operation.start_span("acknowledgement"),
                resumed=self.resumed,
            )
            try:
                with abandon_superseded_loads(anyio.CancelScope):
                    async with watch_acknowledgement(
                        self.interaction,
                        latency=self.root.discord_latency,
                        on_timeout=self.defer_unanswered,
                        on_return=self.final_defer,
                    ) as tasks:
                        self.tasks = tasks
                        if (scope := self.root.config.interaction_scope) is None:
                            await self.route()
                        else:
                            request = await _resolve_request(self.interaction, root=self.root)
                            async with scope(request):
                                await self.route()
            except anyio.get_cancelled_exc_class():
                self.profile.action = ActionStatus.CANCELLED
                self.profile.finish(DispatchDisposition.CANCELLED)
                raise
            except Exception as error:
                if isinstance(error, UnsolvableLayoutError | LayoutSearchExhaustedError):
                    error.context["action"] = self.key
                self.profile.presentation = PresentationStatus.FAILED
                self.profile.finish(DispatchDisposition.DELIVERY_FAILED, error)
                raise

    def responder(self) -> ActionResponder:
        resolved = self.selection.resolved if isinstance(self.selection, _EntityValues) else ()
        return ActionResponder(self.interaction, self.root, resolved)

    async def _fail(self, error: Exception, source: str, disposition: DispatchDisposition) -> None:
        """Hand `error` to the root's error hook and end the dispatch with `disposition`."""
        await self.root.handle_error(self.interaction, error, source)
        self.profile.acknowledge("error_hook")
        self.profile.finish(disposition, error)

    async def _refuse(self, text: TextLike, source: str, disposition: DispatchDisposition) -> None:
        """Answer privately with `text` instead of running anything."""
        await deliver.respond_text(self.interaction, self.presenter.chrome_text(text), ephemeral=True)
        self.profile.presentation = PresentationStatus.WRITTEN
        self.profile.acknowledge(source)
        self.profile.finish(disposition)

    async def begin(self) -> bool:
        """Check the root is open and the actor may use it, then mark the root in use."""
        root = self.root
        # A mount sent through an unwaited interaction response never saw its own message; the
        # click is where it finally learns where it lives. A resumed press is not that click:
        # what it carries is where the question was answered.
        if not self.resumed:
            self.presenter.delivery.note_address(self.interaction.message)
        if await self.refuse_finished():
            return False
        try:
            with self.profile.operation.span(
                "access",
                attributes={"policy": f"{type(root.access).__module__}.{type(root.access).__qualname__}"},
            ):
                decision = await root.access.check(self.interaction)
        except Exception as error:
            await self._fail(error, "access", DispatchDisposition.ACCESS_FAILED)
            return False
        if isinstance(decision, Outsider):
            await self.outsider()
            return False
        if isinstance(decision, Denied):
            reason = root.chrome.not_yours if decision.reason is None else decision.reason
            await self._refuse(reason, "access_denied", DispatchDisposition.ACCESS_DENIED)
            return False
        if not isinstance(decision, Allowed):
            error = TypeError(f"access policy returned unsupported decision {type(decision).__name__}")
            await self._fail(error, "access", DispatchDisposition.ACCESS_FAILED)
            return False
        self.presenter.delivery.touch(self.interaction)
        if root.status is not None:
            root.status = None
            root.invalidate()
        return True

    async def refuse_finished(self) -> bool:
        """Say so when the root has closed, rather than run a handler against state nobody will see.

        A finished root can still be on screen with live controls: its disable-edit may have
        failed, or a replacement may have taken over the session while this message stayed visible.
        """
        if not self.root.finished:
            return False
        await self._refuse(
            self.root.chrome.session_ended, "message_root_finished", DispatchDisposition.MESSAGE_ROOT_FINISHED
        )
        return True

    async def outsider(self) -> None:
        """Answer someone the access policy calls an outsider; only a fresh press can be answered."""
        await self._refuse(self.root.chrome.not_yours, "access_denied", DispatchDisposition.ACCESS_DENIED)

    async def reject(self, disposition: _ControlDisposition) -> None:
        """Answer a control the root no longer runs, redrawing when the message is behind."""
        await _acknowledge(self.interaction, profile=self.profile, source="stale")
        self.profile.presentation = (
            await self.presenter.flush(self.interaction, self.profile)
            if disposition is _ControlDisposition.REFRESH
            else PresentationStatus.ACKNOWLEDGED
        )
        self.profile.finish(DispatchDisposition.STALE)

    def release(self) -> None:
        """Release the action lock early, once the handler's transaction has committed."""
        if self._locked:
            self._locked = False
            self.actions.lock.release()

    async def dispatch_binding(self, binding: ActionBinding) -> None:
        """Apply action policy and the guard to `binding`, then run it."""
        publication = self.presenter.publication
        if binding.mode not in {ActionMode.IMMEDIATE, ActionMode.PARALLEL_READ}:
            with self.profile.operation.span("action_lock"):
                if would_wait(self.actions.lock):
                    # Join the queue in arrival order while Discord accepts the deferral.
                    self.tasks.start_soon(self.defer_unanswered, "action_queue")
                await self.actions.lock.acquire()
            self._locked = True
        try:
            # The action this one waited for may have closed the root, or committed the
            # Screen result that is about to.
            if self._locked:
                if await self.refuse_finished():
                    return
                if self.root.resolving:
                    await self.reject(_ControlDisposition.STALE)
                    return
            disposition, decision = publication.decide_action(
                0 if self.control_message is None else self.control_message,
                self.generation,
                mode=binding.mode,
                repair_message=self.presenter.delivery.message_index(self.interaction)
                if self.control_message is None
                else None,
            )
            self.profile.generation = decision
            if disposition is not _ControlDisposition.RUN:
                await self.reject(disposition)
                return
            if binding.mode is ActionMode.REBASE or self.approved is not None:
                # Resolved inside the lock: outside it, "newest" is whatever happened to be
                # committed before this action started waiting for its turn.
                with self.profile.operation.span("generation"):
                    refreshed = self.rebase(binding)
                if refreshed is None:
                    await self.reject(_ControlDisposition.STALE)
                    return
                binding = refreshed
            # Approval belongs to the challenged control. Reusing its key for a
            # different target must not transfer consent, even under REBASE.
            if self.approved is not None and binding != self.approved:
                await self.reject(_ControlDisposition.STALE)
                return
            admission = await self.admit(binding)
            if not isinstance(admission, Challenge):
                if admission:
                    await self.run(binding)
                return
        finally:
            self.release()
        # Only a challenge falls out of the block above rather than returning from inside it.
        # The dialog is opened with the lock released and the press already over, so every
        # other control on the panel stays live while the actor reads the question.
        await self.challenge(admission, binding)

    async def admit(self, binding: ActionBinding) -> bool | Challenge:
        """Evaluate the action guard before starting the handler transaction.

        Access has already established who may use the panel; the guard decides whether
        this action may run now, for example after a cooldown or confirmation.

        Allow and denial decisions commit staged guard-ledger changes; challenges discard
        them and start a fresh dispatch only after approval. A denial sends its private
        reason without running the handler or committing a new render generation.
        """
        guard = binding.guard
        if guard is None:
            return True
        key = self.key if binding.guard_path is None else repr(binding.guard_path)
        ledger = self.root.guards.for_action(key)
        try:
            with self.profile.operation.span(
                "guard",
                attributes={"guard": f"{type(guard).__module__}.{type(guard).__qualname__}"},
            ):
                origin = await _EventOrigin.of(self.root, self.responder())
                decision = await ledger.check(guard, origin.press(self.selection), approvals=self.approvals)
        except Exception as error:
            await self._fail(error, f"guard:{self.key}", DispatchDisposition.GUARD_FAILED)
            return False
        if isinstance(decision, Challenge):
            return decision
        if decision.allowed:
            return True
        reason = decision.reason
        if reason is None:
            chrome = self.root.chrome
            reason = chrome.not_now if decision.retry_after is None else chrome.try_again_in(decision.retry_after)
        await self._refuse(reason, "guard_denied", DispatchDisposition.GUARD_DENIED)
        return False

    async def challenge(self, challenge: Challenge, binding: ActionBinding) -> None:
        """Put the guard's question to the actor outside the action lock."""
        source = f"guard:{self.key}"
        presenter = self.root.challenge
        if presenter is None:
            error = LayoutInvariantError(
                f"the guard on {self.key!r} challenged this press, but the mount has no challenge presenter"
            )
            await self._fail(error, source, DispatchDisposition.GUARD_FAILED)
            return
        if self.key in self.presenter.publication.form_bindings:
            # The press that opens a modal cannot be challenged: asking spends the response,
            # and a resumed press has no fresh interaction to open the modal through.
            error = LayoutInvariantError(f"a form trigger cannot be challenged, and the guard on {self.key!r} did")
            await self._fail(error, source, DispatchDisposition.GUARD_FAILED)
            return

        async def approve() -> None:
            # Keep approvals on this particular submission, even when several
            # options share the same cooldown or a menu vanishes before admission.
            resumed = _PressDispatch(
                self.root, self.interaction, self.control_key, None, selection=self.selection, resumed=True
            )
            resumed.approved = binding
            resumed.approvals = (*self.approvals, challenge)
            await resumed()

        async def decline() -> None:
            await self.decline(challenge)

        request = ChallengeRequest(self.root, self.interaction, challenge, self.key, approve, decline)
        try:
            with self.profile.operation.span("challenge"):
                await presenter.present(request)
        except Exception as error:
            await self._fail(error, source, DispatchDisposition.GUARD_FAILED)
            return
        self.profile.presentation = PresentationStatus.WRITTEN
        self.profile.acknowledge("challenge_issued")
        self.profile.finish(DispatchDisposition.CHALLENGE_ISSUED)

    async def decline(self, challenge: Challenge) -> None:
        """Note the refusal, and say so when the challenge asked for wording.

        There is nothing to undo: the press was never admitted and the approval that would
        have admitted it was never written.
        """
        with self.root.profiler.operation(
            OperationKind.DISPATCH,
            name=self.key,
            attributes={
                "kind": InteractionKind.PRESS.value,
                "message_root_id": self.root.id,
                "resumed": True,
                "actor": self.interaction.user.id,
            },
        ) as operation:
            if challenge.on_decline is not None:
                await deliver.respond_text(
                    self.interaction, self.presenter.chrome_text(challenge.on_decline), ephemeral=True
                )
            operation.set_result(
                TraceResult(
                    TraceStatus.COMPLETED,
                    None,
                    DispatchResult(
                        DispatchDisposition.CHALLENGE_DECLINED,
                        ActionStatus.NOT_RUN,
                        PresentationStatus.WRITTEN
                        if challenge.on_decline is not None
                        else PresentationStatus.NOT_REQUIRED,
                        GenerationDecision(None, self.presenter.publication.generation),
                    ),
                )
            )

    async def final_defer(self) -> None:
        await _acknowledge(self.interaction, profile=self.profile, source="final_defer")

    async def defer_unanswered(self, source: str = "watchdog") -> None:
        # A modal needs the click's initial response, including when its button
        # was grouped into a select menu and access is still being checked.
        publication = self.presenter.publication
        if self.kind is not InteractionKind.SUBMIT and publication.form_bindings:
            key = self.control_key
            binding = publication.handlers.get(key)
            if binding is not None and isinstance(self.selection, list):
                routed = binding.routed(tuple(self.selection))
                if routed is not None:
                    key = routed.key
            if key in publication.form_bindings:
                return
        if await _acknowledge(self.interaction, profile=self.profile, source=source) and source == "watchdog":
            self.profile.operation.mark_deadline_missed()

    async def act(self, binding: ActionBinding, event: ActionEvent, responder: ActionResponder) -> bool:
        """Commit the handler, release serialization, then start committed continuations.

        Returns False when middleware short-circuited the handler. Middleware can fail or
        be cancelled after the handler commits. Accepted work still belongs to the host in
        that case; releasing and starting it require no checkpoint.
        """
        decision = self.profile.generation
        context = TransactionContext.create(
            f"{type(self.root.component).__name__}.{self.key}",
            actor=ActorRef("discord_user", str(self.interaction.user.id)),
            metadata={"message_root_id": self.root.id, "generation": str(decision.active)},
        )
        request = ActionRequest(
            event, self.key, self.kind, binding.mode, self.generation, decision.active, context, decision.rebased
        )

        async def handle() -> None:
            await self._run_handler(binding, event, context, responder)

        try:
            return await self.actions.run(request, handle, self.profile.operation)
        finally:
            self.release()
            responder._start_after_commit()

    @contextmanager
    def _transaction(self, mode: ActionMode, context: TransactionContext) -> Generator[Transaction]:
        """Run a handler and preserve application commits even for unrendered writes."""
        if mode is ActionMode.PARALLEL_READ:
            with readonly_transaction(transaction_context=context) as tx:
                yield tx
            return
        with transaction(transaction_context=context) as tx:
            tx.after_commit(self.presenter.note_action_commit, key=self.presenter)
            yield tx

    async def _run_handler(
        self, binding: ActionBinding, event: ActionEvent, context: TransactionContext, responder: ActionResponder
    ) -> None:
        root = self.root
        host = root.config.execution_host
        render_lock = self.presenter.lock
        locked = False
        request = event.context if isinstance(event.context, Request) else None
        previous_transaction = None if request is None else request._transaction
        self.actions.origins.add(context.causal_ref())
        try:
            with self._transaction(binding.mode, context) as tx:
                event = replace(event, _transaction=tx)
                responder._transaction = tx
                if request is not None:
                    request._transaction = tx
                responder._action_active = True
                responder._transaction_context = context
                if binding.record is not None:
                    binding.record.record(tx, binding.label)
                await binding.handler(event)
                responder._action_active = False
                if responder._finish_requested or responder._after_commit:
                    if binding.mode is not ActionMode.PARALLEL_READ and tx.context is not context:
                        message = "after-commit work requires a dispatcher-owned transaction, not a nested dispatch"
                        raise RuntimeError(message)
                    if responder._after_commit:
                        assert host is not None
                        host._require_running()
                if responder._finish_requested:
                    # Reserve delivery before commit. Cancellation while acquiring the
                    # lock rolls back the action and leaves its closure unaccepted.
                    if would_wait(render_lock):
                        await _acknowledge(self.interaction, profile=self.profile, source="render_queue")
                    await render_lock.acquire()
                    locked = True
                    if not root.finished:
                        if host is None:
                            message = "action closure requires a running UIExecutionHost"
                            raise RuntimeError(message)
                        host._require_running()
            if responder._finish_requested:
                # Commit, capture the terminal view, and accept closure without another
                # checkpoint. The host executes delivery and cleanup outside the action.
                root._accept_finish_locked(interaction=responder.interaction)
                responder._finish_accepted = True
        finally:
            self.actions.origins.discard(context.causal_ref())
            responder._action_active = False
            responder._transaction_context = None
            responder._transaction = None
            if request is not None:
                request._transaction = previous_transaction
            if locked:
                render_lock.release()

    async def complete(self, responder: ActionResponder, busy: _BusyPaint | None = None) -> None:
        """Present a committed action's result and end the dispatch."""
        self.profile.acknowledge("action")
        self.presenter.delivery.renew(self.interaction, resumed=self.resumed)
        painted = busy is not None and await busy.close()
        # Every action gets a paint for a slow load of its result, unless the handler's still shows.
        loading = (
            None
            if painted
            else _BusyPaint(
                self.presenter,
                self.control_key,
                BusySpec() if busy is None else busy.spec,
                self.interaction,
                self.profile,
                resumed=self.resumed,
                held=True,
            )
        )
        try:
            self.profile.presentation = await self._present_result(responder, loading)
        except Exception as error:
            self.profile.presentation = PresentationStatus.FAILED
            self.profile.finish(DispatchDisposition.DELIVERY_FAILED, error)
            raise
        # Even an unchanged action must clear a visible busy indicator.
        if painted and busy is not None and self.profile.presentation is not PresentationStatus.WRITTEN:
            await busy.restore()
        self.profile.finish(DispatchDisposition.COMPLETED)

    async def _present_result(self, responder: ActionResponder, busy: _BusyPaint | None) -> PresentationStatus:
        if responder._after_commit:
            await _acknowledge(self.interaction, profile=self.profile, source="after_commit")
        failures = FailureCollector("action committed, but its subsequent work failed")
        await responder._wait_after_commit(failures)
        presentation = PresentationStatus.NOT_REQUIRED
        with failures:
            if responder._finish_accepted or self.root.finished:
                await self.root.wait()
                # Closing through the original message can leave the button press unanswered.
                await _acknowledge(self.interaction, profile=self.profile, source="finish")
                presentation = PresentationStatus.WRITTEN
            else:
                presentation = await self.presenter.flush(self.interaction, self.profile, busy)
        failures.raise_group()
        return presentation


class _PressDispatch(_Dispatch):
    """A button press or a select menu choice on one of the root's messages."""

    def __init__(
        self,
        root: AnyMessageRoot,
        interaction: discord.Interaction,
        key: str,
        generation: int | None,
        *,
        selection: _SelectionValues = None,
        resumed: bool = False,
    ) -> None:
        super().__init__(root, interaction, key, generation, selection=selection, resumed=resumed)
        self.grouped_press = False
        self.kind = InteractionKind.PRESS if selection is None else InteractionKind.SELECTION
        self.control_message = self.presenter.delivery.message_index(interaction)

    @override
    def live_generation(self) -> int:
        assert self.control_message is not None
        return self.presenter.publication.message_generation(self.control_message)

    @override
    def rebase(self, binding: ActionBinding) -> ActionBinding | None:
        publication = self.presenter.publication
        control = publication.control(self.control_key)
        current = publication.handlers.get(self.control_key)
        if current is None or not _accepts_input(control, self.selection):
            return None
        if isinstance(self.selection, list):
            if self.grouped_press != isinstance(current.handler, RouteSelection):
                return None
            current = current.routed(tuple(self.selection))
        return current if current is not None and current.key == self.key and current.mode is binding.mode else None

    @override
    async def outsider(self) -> None:
        answer = self.root.answer_outsider
        if answer is None or self.resumed:
            await super().outsider()
            return
        match self.selection:
            case list() as values:
                press = OutsiderPress(self.control_key, tuple(values))
            case _EntityValues(refs=refs):
                press = OutsiderPress(self.control_key, tuple(str(ref.id) for ref in refs))
            case None:
                press = OutsiderPress(self.control_key)
        try:
            with self.profile.operation.span("outsider"):
                answered = await answer(self.interaction, press)
        except Exception as error:
            await self._fail(error, "outsider", DispatchDisposition.ACTION_FAILED)
            return
        if not answered:
            await super().outsider()
            return
        self.profile.presentation = PresentationStatus.WRITTEN
        self.profile.acknowledge("outsider")
        self.profile.finish(DispatchDisposition.OUTSIDER_ANSWERED)

    @override
    async def route(self) -> None:
        publication = self.presenter.publication
        interaction = self.interaction
        # Judged before `begin`, which can teach an unlocated root this message's id.
        unknown_source = (
            self.root.max_messages > 1
            and self.generation is not None
            and not self.resumed
            and self.control_message == 0
            and interaction.message is not None
            and publication.first.message_id not in {None, interaction.message.id}
        )
        if not await self.begin():
            return
        disposition = publication.check_control_source(
            None if unknown_source else self.control_message, self.generation
        )
        if disposition is not _ControlDisposition.RUN:
            await self.reject(disposition)
            return
        with self.profile.operation.span("binding"):
            binding = publication.handlers.get(self.key)
        if binding is None:
            # A click raced a re-render that removed the control; acknowledge and move on.
            self.profile.presentation = await self.presenter.flush(interaction, self.profile)
            self.profile.finish(DispatchDisposition.MISSING)
            return
        if isinstance(binding, _RenewalBinding):
            await self._restore_renewal(binding)
            return
        if not _accepts_input(publication.control(self.control_key), self.selection):
            if self.selection is None:
                await self.reject(_ControlDisposition.STALE)
                return
            binding = None
        elif isinstance(self.selection, list):
            self.grouped_press = isinstance(binding.handler, RouteSelection)
            with self.profile.operation.span("selection"):
                binding = binding.routed(tuple(self.selection))
            if binding is not None:
                self.key = binding.key
        if binding is None:
            await _acknowledge(interaction, profile=self.profile, source="invalid_selection")
            self.profile.presentation = PresentationStatus.ACKNOWLEDGED
            self.profile.finish(DispatchDisposition.INVALID_SELECTION)
            return
        await self.dispatch_binding(binding)

    @override
    async def run(self, binding: ActionBinding) -> None:
        busy = (
            None
            if binding.busy is None
            else _BusyPaint(
                self.presenter, self.control_key, binding.busy, self.interaction, self.profile, resumed=self.resumed
            )
        )
        if busy is not None:
            self.tasks.start_soon(busy.show_when_slow)
        responder = self.responder()
        # An action still receives a press when the planner placed it in a menu.
        event = (await _EventOrigin.of(self.root, responder)).press(None if self.grouped_press else self.selection)
        try:
            handled = await self.act(binding, event, responder)
        except Exception as error:
            self.profile.action = ActionStatus.FAILED
            # Before the error hook: the failed action leaves no flush behind, so without
            # this the panel would sit on "working" with every control dead.
            restore = binding.busy is not None and binding.busy.restore_on_error
            if busy is not None and await busy.close() and restore:
                await busy.restore()
            await self._fail(error, f"action:{self.key}", DispatchDisposition.ACTION_FAILED)
            return
        self.profile.action = ActionStatus.HANDLED if handled else ActionStatus.SHORT_CIRCUITED
        await self.complete(responder, busy)

    async def _restore_renewal(self, binding: _RenewalBinding) -> None:
        """Restore the latest application tree through a renewal click's fresh authority."""
        presenter = self.presenter
        profile = self.profile
        acknowledge = False
        failure: Exception | None = None
        async with presenter.rendering(profile.operation, interaction=self.interaction, dispatch=profile):
            source = presenter.delivery.accept_renewal(self.interaction, binding, self.generation)
            if source is None:
                acknowledge = True
            else:
                try:
                    presented = await presenter.restore(source, profile=profile.operation)
                except Exception as error:
                    failure = error
                else:
                    if presented.status is PresentationStatus.WRITTEN:
                        profile.presentation = PresentationStatus.WRITTEN
                        if presented.interaction_written:
                            profile.acknowledge("interaction_write")
                    acknowledge = not presented.interaction_written
        if failure is not None:
            profile.presentation = PresentationStatus.FAILED
            await self._fail(failure, "renewal", DispatchDisposition.ACTION_FAILED)
            return
        if acknowledge:
            await _acknowledge(self.interaction, profile=profile, source="renewal")
            if profile.presentation is PresentationStatus.NOT_REQUIRED:
                profile.presentation = PresentationStatus.ACKNOWLEDGED
        profile.finish(DispatchDisposition.COMPLETED)


class _ScreenResultDispatch(_PressDispatch):
    """A completed child screen's result, run as a fresh serialized action on its parent.

    The child's interaction identifies the actor and supplies reply authority; it never
    supplies an edit handle for the parent's message.
    """

    def __init__(
        self,
        root: AnyMessageRoot,
        interaction: discord.Interaction,
        callback: Callable[[ActionEvent[Request[Any]]], Awaitable[None]],
    ) -> None:
        super().__init__(root, interaction, "screen:result", None, resumed=True)
        self.control_message = None
        self._callback = callback
        self.accepted = False
        """Whether the callback returned while the parent was still open."""

    @override
    def live_generation(self) -> int:
        return self.presenter.publication.generation

    @override
    def rebase(self, binding: ActionBinding) -> ActionBinding | None:
        return binding

    @override
    async def route(self) -> None:
        async def accept(event: ActionEvent) -> None:
            # The Discord event resolver supplies a parent-scoped Request; the generic
            # dispatch machinery erases invocation contexts to support other bindings.
            scope = InteractionScope.at(ROOT, self.root.runtime.placements.selected)
            await scope.invoke(self._callback, cast(ActionEvent[Any], event))
            if self.root.finished:
                message = "parent screen closed before accepting its child result"
                raise RuntimeError(message)
            self.accepted = True

        await self.dispatch_binding(ActionBinding(self.key, accept))

    @override
    async def run(self, binding: ActionBinding) -> None:
        # Access and shutdown are checked after acquiring the parent's lock: either
        # can change while another action holds it.
        if await self.begin():
            await super().run(binding)


class _SubmitDispatch(_Dispatch):
    """A modal submission, parsed against its form before the handler runs.

    Under `REBASE` it runs the newest render-declared binding for its key, but only when
    that binding parses the same field keys; see `MessageRoot.dispatch_submit`.
    """

    kind = InteractionKind.SUBMIT

    def __init__(
        self,
        root: AnyMessageRoot,
        interaction: discord.Interaction,
        key: str,
        generation: int | None,
        binding: _SubmitBinding,
        values: Mapping[str, object],
    ) -> None:
        super().__init__(root, interaction, key, generation)
        self.binding = binding
        self.values = values
        """What the reader typed, keyed by field."""
        self.missing = False
        """Whether rebasing found no current binding that parses these fields."""

    @property
    def spec(self) -> FormSpec:
        assert self.binding.spec is not None
        return self.binding.spec

    @override
    def rebase(self, binding: ActionBinding) -> ActionBinding | None:
        newest = self.presenter.publication.form_bindings.get(self.key)
        self.missing = newest is None or newest.spec.field_keys != self.spec.field_keys
        if newest is None or self.missing:
            return self.binding
        return _SubmitBinding(
            self.key,
            newest.on_submit,
            self.binding.mode,
            label=newest.label,
            record=newest.record,
            # Parse against the new schema, but measure changes from the form the reader opened.
            spec=newest.spec.with_prefill(
                {
                    field.key: self.spec.prefill.get(field.key, field.default)
                    for field in self.spec.items
                    if isinstance(field, FormField)
                }
            ),
            unavailable=newest.unavailable,
        )

    @override
    async def route(self) -> None:
        if await self.begin():
            await self.dispatch_binding(self.binding)

    @override
    async def run(self, binding: ActionBinding) -> None:
        unavailable = self.binding.unavailable
        if self.missing and unavailable is not None:
            await self._refuse(unavailable, "form_unavailable", DispatchDisposition.STALE)
            return
        spec = binding.spec if isinstance(binding, _SubmitBinding) and binding.spec is not None else self.spec
        try:
            with self.profile.operation.span("form_evaluation"):
                evaluation = await spec.evaluate(self.values, chrome=self.root.chrome)
            responder = self.responder()
            origin = await _EventOrigin.of(self.root, responder)
            event = origin.submit(evaluation)
            submission = binding

            async def retry() -> None:
                await responder.retry_form(
                    replace(spec.for_retry(evaluation), on_submit=submission.handler, mode=submission.mode),
                    evaluation.errors,
                    key=self.key,
                    generation=self.presenter.publication.generation if self.generation is None else self.generation,
                    actor_id=self.interaction.user.id,
                    label=submission.label,
                    record=submission.record,
                    unavailable=submission.unavailable if isinstance(submission, _SubmitBinding) else None,
                )

            if evaluation.errors and spec.on_invalid is not None:
                event = origin.submit(evaluation, retry)
                invalid_handler = spec.on_invalid

                async def handle_invalid(submission: SubmitEvent) -> None:
                    assert isinstance(submission, InvalidSubmitEvent)
                    await invalid_handler(submission)

                binding = replace(binding, handler=handle_invalid, record=None)
            elif evaluation.errors and spec.validation is FormValidationMode.RETRY:
                await retry()
                self.profile.presentation = PresentationStatus.WRITTEN
                self.profile.acknowledge("validation_retry")
                self.profile.finish(DispatchDisposition.VALIDATION_RETRY)
                return
            handled = await self.act(binding, event, responder)
            self.profile.action = ActionStatus.HANDLED if handled else ActionStatus.SHORT_CIRCUITED
        except Exception as error:
            self.profile.action = ActionStatus.FAILED
            await self._fail(error, f"form:{self.key}", DispatchDisposition.ACTION_FAILED)
            return
        await self.complete(responder)
