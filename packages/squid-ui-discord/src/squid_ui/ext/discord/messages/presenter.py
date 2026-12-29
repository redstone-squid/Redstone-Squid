"""Load, plan and draw a Discord root under its render lock.

Delivery settles each candidate before the presenter follows visible resources.
"""

# BasedPyright thinks a task group may swallow an exception, so names bound inside one look unbound.
# pyright: reportPossiblyUnboundVariable=false

import asyncio
import logging
from collections.abc import AsyncGenerator, Awaitable, Callable, Sequence
from contextlib import ExitStack, asynccontextmanager, nullcontext
from dataclasses import dataclass, replace
from functools import partial
from typing import TYPE_CHECKING, Any

import anyio

import discord
from squid_reactivity.transactions import TransactionCommit
from squid_ui.authoring.semantic import Document, LayoutNode, Status
from squid_ui.content.text import Text, TextLike, discord_text
from squid_ui.errors import LayoutInvariantError, LayoutSearchExhaustedError, UnsolvableLayoutError
from squid_ui.ext.discord import delivery as deliver
from squid_ui.ext.discord.acknowledgement import would_wait
from squid_ui.ext.discord.capabilities import DiscordAdapterCapability
from squid_ui.ext.discord.messages.candidates import (
    _BusyPaint,
    _Candidate,
    _DispatchProfile,
    _DrawnMessage,
    _MessagePlan,
    _PlanEnvironment,
    _PlannedRender,
    _RenewalBinding,
)
from squid_ui.ext.discord.messages.contracts import MessageRootStatus, RenewEphemeral
from squid_ui.ext.discord.messages.delivery import _MessageDelivery, _Presentation
from squid_ui.ext.discord.messages.payload import MessageMode
from squid_ui.ext.discord.messages.reconciliation import (
    _acknowledge,
    _Renewal,
    _Send,
    _Update,
)
from squid_ui.ext.discord.messages.wiring import (
    AnyMountedView,
    ClassicMountedView,
    MountedView,
    _disable_controls,
    _Wiring,
)
from squid_ui.ext.discord.planning.discord import CLASSIC_TARGET_ID, V2_TARGET_ID
from squid_ui.ext.discord.primitives.nodes import Button, Row
from squid_ui.ext.discord.rendering.classic import ClassicRenderer
from squid_ui.ext.discord.rendering.pipeline import MountedRenderer, RenderedMessage
from squid_ui.ext.discord.rendering.v2 import V2Renderer
from squid_ui.ext.discord.target_types import DiscordTarget
from squid_ui.factories.controls import action, action_row
from squid_ui.interactions import ActionBinding, PressEvent
from squid_ui.paths import Path
from squid_ui.planning.explain import Explanation, explain
from squid_ui.planning.planner import plan as plan_document
from squid_ui.planning.planner import plan_request
from squid_ui.planning.request import PlanRequest
from squid_ui.planning.result import PlanResult, PlanSeverity
from squid_ui.planning.spread import plan_spread
from squid_ui.planning.target import AnyTarget
from squid_ui.profiling import (
    NOOP_OPERATION,
    OperationKind,
    OperationRecorder,
    PresentationStatus,
    TraceLink,
    TraceResult,
    TraceStatus,
)
from squid_ui.routing import RouteRef
from squid_ui.runtime.loading import prepare_delivery_reads
from squid_ui.runtime.owner import RenderCandidate
from squid_ui.runtime.tasks import unwrap_single_error
from squid_ui.runtime.tree import ComponentTree

if TYPE_CHECKING:
    from squid_ui.ext.discord.messages.root import AnyMessageRoot

logger = logging.getLogger(__name__)

# How long a load may run before its interaction is deferred. Most loads take under 100 ms,
# and finishing within the grace lets the new screen answer the interaction in one request.
LOAD_DEFER_GRACE = 0.25


@dataclass(frozen=True, slots=True)
class _DiscordBinding:
    """The renderer, native view factory, and message mode selected by a Discord dialect."""

    mode: MessageMode
    render_capability: DiscordAdapterCapability
    renderer: Callable[[AnyMessageRoot, float | None], MountedRenderer[Any]]

    @staticmethod
    def of(target: AnyTarget) -> _DiscordBinding:
        binding = _BINDINGS.get(target.dialect.id)
        if binding is None:
            known = ", ".join(sorted(_BINDINGS))
            message = f"squid_ui.ext.discord cannot mount dialect {target.dialect.id!r} (known: {known})"
            raise LayoutInvariantError(message)
        return binding


_BINDINGS: dict[str, _DiscordBinding] = {
    V2_TARGET_ID: _DiscordBinding(
        mode=MessageMode.COMPONENTS_V2,
        render_capability=DiscordAdapterCapability.RENDER_V2,
        renderer=lambda message_root, timeout: V2Renderer(
            limits=message_root.limits,
            view_factory=lambda: MountedView(message_root, timeout),
        ),
    ),
    CLASSIC_TARGET_ID: _DiscordBinding(
        mode=MessageMode.CLASSIC,
        render_capability=DiscordAdapterCapability.RENDER_CLASSIC,
        renderer=lambda message_root, timeout: ClassicRenderer(
            limits=message_root.limits,
            view_factory=lambda: ClassicMountedView(message_root, timeout),
            always_view=True,
        ),
    ),
}


class _Presenter[RenderTargetT: DiscordTarget]:
    """Show one message root's component tree on Discord, one candidate generation at a time.

    Every operation that can replace what Discord shows holds `lock`. Handler execution
    stays outside it; only staged generations and terminal teardown serialize.
    """

    def __init__(
        self,
        root: AnyMessageRoot,
        binding: _DiscordBinding,
    ) -> None:
        self.root = root
        """The root whose configuration this presents and whose views dispatch back to it."""
        self._binding = binding
        self.lock = asyncio.Lock()
        self._before_wait: Callable[[], Awaitable[object]] | None = None
        self.delivery = _MessageDelivery[RenderTargetT](root, self.plan_environment)
        self.publication = self.delivery.publication
        self._document_tree: ComponentTree[RenderTargetT, Any] | None = None
        self._document_status: TextLike | None = None
        self._document: Document[RenderTargetT, Any] | None = None
        self._closing: tuple[LayoutNode[Any, Any], ...] = ()

    def note_action_commit(self, commit: TransactionCommit) -> None:
        # Direct subscriptions already invalidate every affected render cache. A write to
        # unrendered state still needs application commit hooks, including persistence,
        # even when the existing tree and visible generation can be reused.
        if commit.patches:
            self.publication.mark_behind()

    def chrome_text(self, text: TextLike, *, plain: bool = False) -> str:
        document = Text(text).document(self.root.localization)
        return document.plain() if plain else discord_text(document)

    async def _apply_expiry_arm(self, profile: OperationRecorder) -> PresentationStatus | None:
        policy = self.delivery.take_expiry()
        if policy is None:
            return None
        if isinstance(policy, RenewEphemeral):
            candidate = self.draw(self.plan_renewal(), profile=profile)
            presented = await self.delivery.present(candidate, _Renewal(), profile=profile)
            if presented.status is PresentationStatus.ABANDONED:
                logger.debug("mount %s could not arm renewal before its edit handle expired", self.root.id)
            return presented.status
        self.root.status = self.root.chrome.updates_paused
        self.root.invalidate()
        return None

    # --- Planning and drawing ----------------------------------------------------------

    def stage_view(self, *, disabled: bool = False) -> AnyMountedView:
        """Stage a render of the component's current state into a fresh view, committing none of it.

        A staged generation is not the mount's state: nothing here moves handlers,
        lifecycle hooks, page positions or the live generation, so handing one to a send
        path shows Discord a generation the mount does not own. A view staged here and
        never delivered is superseded by the next one.
        """
        self.publication.supersede()
        return self.stage(disabled=disabled).views[0]

    def stage(self, *, disabled: bool = False, keep_routed: bool = False) -> _Candidate[RenderTargetT]:
        """Render and draw one candidate generation, publishing none of it.

        Runs no `on_load`, because it cannot: the paths that can await one stage through
        `stage_loaded`, and the terminal and stage-only paths deliberately do not.
        """
        if self.publication.pending is not None:
            message = "a delivery candidate is already staged"
            raise RuntimeError(message)
        runtime = self.root.runtime
        with self.root.presentation_scope():
            render = runtime.prepare(terminal=self.root.finished)
            try:
                candidate = self.draw(self.plan_tree(render), disabled=disabled, keep_routed=keep_routed)
            except BaseException:
                runtime.discard(render)
                raise
        self.publication.stage_only(candidate)
        return candidate

    def stage_terminal(self, *, expired: bool) -> _Candidate[RenderTargetT]:
        """Stage the disabled view a closing root leaves behind, replacing any staged render.

        An expired root keeps its routed controls and ends with a way to continue, if it has one.
        """
        self.publication.supersede()
        destination = self.root.resume_at() if expired and self.root.resume_at is not None else None
        if self.publication.status is MessageRootStatus.RENEWAL_ARMED and destination is None:
            return self.draw(self.plan_renewal(), disabled=True)
        if destination is not None:
            self._closing, self._document_tree = self._resume_nodes(destination), None
            try:
                return self.stage(disabled=True, keep_routed=True)
            except UnsolvableLayoutError, LayoutSearchExhaustedError:
                # The screen already fills its messages, so show it without the button.
                self._closing, self._document_tree = (), None
        return self.stage(disabled=True, keep_routed=expired)

    def _resume_nodes(self, destination: RouteRef) -> tuple[LayoutNode[Any, Any], ...]:
        chrome = self.root.chrome
        # Only the pressed message can be replaced. A screen spread over several opens anew instead.
        in_place = destination.in_place_id is not None and len(self.publication.messages) <= 1
        return (
            Status(chrome.screen_closed),
            action_row(action(chrome.continue_step, destination, key="__squid_resume", in_place=in_place)),
        )

    def _document_for(self, tree: ComponentTree[RenderTargetT, Any]) -> Document[RenderTargetT, Any]:
        """Build the authored document once for an identical runtime tree and status."""
        status = self.root.status
        if tree is self._document_tree and status == self._document_status and self._document is not None:
            return self._document
        nodes = (*tree.nodes, *self._closing) if status is None or self._closing else (*tree.nodes, Status(status))
        document = Document(nodes, tree.assets, tree.document_key)
        self._document_tree = tree
        self._document_status = status
        self._document = document
        return document

    def _plan_request(self) -> PlanRequest[Any, RenderTargetT, Any]:
        root = self.root
        return PlanRequest(
            target=root.target,
            chrome=root.config.chrome,
            localization=root.localization,
            palette=root.palette,
            strict=root.strict,
            nav=root.nav,
            session=root.presentation,
        )

    def explain(self, part: str | None = None) -> Explanation:
        """Explain the most recently planned document as a single message."""
        if self._document is None:
            message = "the screen has not been planned yet"
            raise RuntimeError(message)
        return explain(self._document, self._plan_request(), part=part)

    def plan_environment(self) -> _PlanEnvironment:
        root = self.root
        return _PlanEnvironment(
            root.target,
            root.config.chrome,
            root.localization,
            root.palette,
            root.strict,
            root.nav,
            root.status,
            root.presentation.revision,
        )

    def plan_tree(
        self, render: RenderCandidate[RenderTargetT], profile: OperationRecorder = NOOP_OPERATION
    ) -> _PlannedRender[RenderTargetT]:
        """Plan one complete component tree without constructing Discord objects."""
        root = self.root
        tree = render.tree
        frontend = root.target.adapter.frontend or root.target.adapter.name
        for component in tree.components.values():
            if component.event_frontend is not None and component.event_frontend != frontend:
                message = f"{type(component).__name__} requires frontend {component.event_frontend!r}, got {frontend!r}"
                raise TypeError(message)
        later: tuple[PlanResult, ...] = ()
        anchors: tuple[Path | None, ...] = ()
        with profile.span("planner") as planner_span:
            try:
                if root.max_messages > 1:
                    spread = plan_spread(
                        self._document_for(tree),
                        self._plan_request(),
                        max_messages=root.max_messages,
                        retained=self.publication.anchors,
                        snapshot=self.publication.plan_cache,
                    )
                    result, *rest = spread.messages
                    later, anchors = tuple(rest), spread.anchors
                    session_updates = (
                        *(update for message in spread.messages for update in message.session_updates),
                        *spread.session_updates,
                    )
                else:
                    result = plan_request(
                        self._document_for(tree),
                        self._plan_request(),
                        snapshot=self.publication.plan_cache,
                    )
                    session_updates = result.session_updates
            except (UnsolvableLayoutError, LayoutSearchExhaustedError) as error:
                error.context["screen"] = f"{type(root.component).__module__}.{type(root.component).__qualname__}"
                raise
            planner_span.set_attribute("cache_hit", result.metrics.cache_hit)
            planner_span.set_attribute("reuse", result.metrics.reuse.value)
            planner_span.set_attribute("target_evaluations", result.metrics.target_evaluations)
            planner_span.set_attribute("work_used", result.metrics.work_used)
            planner_span.set_attribute("generated_states", result.metrics.generated_states)
        profile.increment("planner.calls")
        profile.increment("planner.cache_hits", int(result.metrics.cache_hit))
        profile.increment("planner.target_evaluations", result.metrics.target_evaluations)
        profile.increment("planner.work_used", result.metrics.work_used)
        profile.increment("planner.generated_states", result.metrics.generated_states)
        # Adaptation events record ordinary layout choices, such as showing actions as buttons.
        # Only lost content or a warning is worth logging.
        degraded = tuple(
            event
            for message in (result, *later)
            for event in message.report.events
            if event.severity != PlanSeverity.ADAPTATION
        )
        if degraded:
            logger.warning("layout degraded: %s", "; ".join(event.message for event in degraded))
        messages = tuple(_MessagePlan.from_plan(message) for message in (result, *later))
        return _PlannedRender(
            messages,
            render,
            {key: binding for message in messages for key, binding in message.bindings.items()},
            {key: binding for message in messages for key, binding in message.plan.form_bindings.items()},
            session_updates,
            anchors,
        )

    def draw(
        self,
        planned: _PlannedRender[RenderTargetT],
        *,
        disabled: bool = False,
        keep_routed: bool = False,
        profile: OperationRecorder = NOOP_OPERATION,
    ) -> _Candidate[RenderTargetT]:
        """Draw every planned message into a candidate generation."""
        generation = self.publication.issue_generation()
        wiring = _Wiring(self.root, generation)
        drawn: list[_DrawnMessage] = []
        with ExitStack() as cleanup:
            with profile.span("renderer"):
                for index, message in enumerate(planned.messages):
                    # Only the first message's view owns the root's idle timer.
                    timeout = self.delivery.remaining_timeout() if index == 0 else None
                    presentation = self._renderer(timeout).draw(message.plan.scene, plan=message.plan, wire=wiring)
                    rendered = RenderedMessage(presentation, message.plan)
                    view = rendered.payload.view
                    if not isinstance(view, MountedView | ClassicMountedView):
                        error = "mounted Discord renderer returned the wrong view type"
                        raise TypeError(error)
                    cleanup.callback(view.stop)
                    if disabled:
                        _disable_controls(view, keep_routed=keep_routed)
                    drawn.append(_DrawnMessage(message, view, rendered))
            if wiring.keys != set(planned.handlers) or drawn[0].rendered.assets != planned.assets:
                message = "Discord drawing changed the planned action or attachment shape"
                raise LayoutInvariantError(message)
            cleanup.pop_all()
        return _Candidate(planned, tuple(drawn), generation)

    def preflight(
        self,
        render: RenderCandidate[RenderTargetT],
        *,
        profile: OperationRecorder = NOOP_OPERATION,
    ) -> _Candidate[RenderTargetT]:
        """Plan first, returning an undrawn candidate only when the live messages already show it."""
        reused = self.publication.reuse_adopted(render)
        if reused is not None:
            profile.increment("planner.owner_hits")
            return _Candidate(reused)
        planned = self.plan_tree(render, profile)
        if self.publication.same_as_live(planned):
            return _Candidate(planned)
        return self.draw(planned, profile=profile)

    def plan_renewal(self) -> _PlannedRender[RenderTargetT]:
        """Plan the compact framework-owned renewal screen without rendering the component.

        Its one button carries a `_RenewalBinding`, which dispatch recognizes and never runs.
        """
        root = self.root
        policy = root.expiry
        if not isinstance(policy, RenewEphemeral):
            message = "a renewal screen requires RenewEphemeral policy"
            raise TypeError(message)

        async def renew_marker(event: PressEvent) -> None:
            return None

        label = root.chrome.continue_session if policy.label is None else policy.label
        document = Document(
            (
                Status(root.chrome.session_expiring),
                Row((Button(label, renew_marker, "__squid_continue_session"),)),
            )
        )
        plan = plan_document(
            document,
            target=root.target,
            chrome=root.config.chrome,
            localization=root.localization,
            palette=root.palette,
            strict=root.strict,
            nav=lambda state: (),
            session=root.presentation,
            snapshot=self.publication.plan_cache,
        )
        message = _MessagePlan.from_plan(plan)
        bindings: dict[str, ActionBinding] = {
            key: _RenewalBinding(key, binding.handler, binding.mode, binding.routes, binding.guard, binding.busy)
            for key, binding in message.bindings.items()
        }
        return _PlannedRender((replace(message, bindings=bindings),), None, bindings)

    def _renderer(self, timeout: float | None) -> MountedRenderer[Any]:
        return self._binding.renderer(self.root, timeout)

    async def repaint(
        self,
        busy_key: str | None,
        pending: str | None,
        update: _Update,
        *,
        held: bool = False,
    ) -> deliver.EditHandle | None:
        """Draw the first message's confirmed scene with its existing control IDs.

        A busy paint applies `pending` to the pressed button and disables all controls.
        The restore draws the original controls. Both use the confirmed scene because
        the handler may still have a transaction open. With `held`, the caller already
        holds the render lock.
        """
        async with nullcontext() if held else self.rendering(interaction=update.interaction):
            if self.root.finished:
                return None
            plan = self.publication.repaint_plan()
            if plan is None:
                return None
            busy = busy_key is not None
            relabel = (busy_key, pending) if busy_key is not None and pending is not None else None
            wiring = _Wiring(self.root, self.publication.generation, relabel)
            # No timeout on the paint: the committed view still owns the mount's idle timer,
            # and a second one would race it. For the same reason the paint is never
            # `stop()`ed -- it shares the committed generation's custom ids, so unregistering
            # it would take the live controls' dispatch entries with it.
            presentation = self._renderer(None).draw(plan.scene, plan=plan, wire=wiring)
            if busy and presentation.view is not None:
                _disable_controls(presentation.view)
            return await self.delivery.repaint(presentation, update)

    # --- Loading and presenting --------------------------------------------------------

    @asynccontextmanager
    async def rendering(
        self,
        profile: OperationRecorder = NOOP_OPERATION,
        *,
        interaction: discord.Interaction | None = None,
        dispatch: _DispatchProfile | None = None,
        destination: deliver.MessageDestination | None = None,
    ) -> AsyncGenerator[None]:
        """Hold the render lock for delivery, then wait for service cleanup.

        Cleanup can render again, so release the lock before waiting for it.
        """
        # Only the lock owner may install a callback. Background refreshes must
        # never consume a concurrent click's initial response.
        before_wait: Callable[[], Awaitable[object]] | None = None
        if isinstance(destination, deliver._InteractionDestination):
            before_wait = destination.defer
        elif interaction is not None:
            before_wait = partial(_acknowledge, interaction, profile=dispatch, source="render")
        with profile.span("render_lock"):
            if before_wait is not None and would_wait(self.lock):
                await before_wait()
            await self.lock.acquire()
        try:
            self._before_wait = before_wait
            with self.root.presentation_scope():
                yield
        finally:
            self._before_wait = None
            self.lock.release()
            if not self.root.finished:
                await self._wait_services()

    async def _wait_services(self) -> None:
        """Give service cleanup time to finish, even when this operation is cancelled."""
        with anyio.CancelScope(shield=True):
            try:
                await self.root.runtime.wait_services(allow_reentry=True)
            except Exception:
                logger.exception("service cleanup failed for mount %s", self.root.id)

    async def stage_loaded(
        self,
        *,
        disabled: bool = False,
        profile: OperationRecorder = NOOP_OPERATION,
        preflight: bool = False,
        reuse_committed: bool = False,
    ) -> _Candidate[RenderTargetT]:
        """Load the component tree, then plan and draw a candidate.

        With `preflight`, a candidate whose plan the live messages already show comes back
        undrawn. Atomic resources settle before drawing, so their pending state never becomes
        a visible candidate. Explicit resources instead show a pending state and settle after
        delivery. No candidate is committed here.
        """
        runtime = self.root.runtime
        before_wait = self._before_wait
        # Error routing downstream of a mount is isinstance-based, so a lone load failure
        # must escape the preparation task group as itself.
        with unwrap_single_error():
            async with anyio.create_task_group() as tasks:

                async def defer_after_grace() -> None:
                    assert before_wait is not None
                    await anyio.sleep(LOAD_DEFER_GRACE)
                    # Once sent, a deferral must finish: Discord may record it either way.
                    with anyio.CancelScope(shield=True):
                        await before_wait()

                async def start_grace() -> None:
                    tasks.start_soon(defer_after_grace)

                render = await runtime.load(
                    reuse_committed=reuse_committed,
                    before_load=None if before_wait is None else start_grace,
                    profile=profile,
                )
                tasks.cancel_scope.cancel()
        try:
            if preflight and not disabled:
                with profile.span("preflight"):
                    return self.preflight(render, profile=profile)
            with profile.span("draw"):
                return self.draw(self.plan_tree(render, profile), disabled=disabled, profile=profile)
        except BaseException:
            if not render.settled:
                runtime.discard(render)
            raise

    async def _present_async_update(self, update: _Update, profile: OperationRecorder) -> PresentationStatus:
        """Present the latest coalesced status of async bindings, if it changed the scene."""
        try:
            candidate = await self.stage_loaded(profile=profile, preflight=True)
            presented = await self.delivery.present(candidate, update, profile=profile)
        except Exception:
            logger.exception("mount %s could not deliver an async binding update", self.root.id)
            return PresentationStatus.ABANDONED
        return presented.status

    async def present_live(
        self,
        candidate: _Candidate[RenderTargetT],
        intent: _Send | _Update,
        *,
        profile: OperationRecorder,
        busy: _BusyPaint | None = None,
    ) -> _Presentation:
        """Overlap reads with delivery, then settle visible resources after commit.

        A delivery that left the screen unchanged while a load is still pending shows `busy`
        if the load outlives the pending threshold, so a slow page turn is not mistaken for
        an ignored press.
        """
        if isinstance(intent, _Send):
            # Start the idle timeout at delivery, after loading the initial tree.
            self.delivery.touch()
        reads = () if candidate.drawn is None else candidate.tree.async_bindings
        async with prepare_delivery_reads(reads):
            presented = await self.delivery.present(candidate, intent, profile=profile)
            if presented.status is PresentationStatus.ABANDONED:
                return presented
            if isinstance(intent, _Send):
                self.root._watch_expiry()
                intent = _Update()
            if self.publication.status is not MessageRootStatus.RENEWAL_ARMED:
                unchanged = presented.status is PresentationStatus.UNCHANGED
                update = _Update(intent.through, intent.source)
                if not await self._settle_visible(update, profile, busy if unchanged else None):
                    self.publication.mark_dirty()
            return presented

    async def _settle_visible(self, update: _Update, profile: OperationRecorder, busy: _BusyPaint | None) -> bool:
        """Settle visible resources after commit, painting `busy` while a slow load runs."""
        redrawn: PresentationStatus = PresentationStatus.UNCHANGED

        async def redraw() -> bool:
            nonlocal redrawn
            if busy is not None:
                await busy.close()
            redrawn = await self._present_async_update(update, profile)
            return redrawn is not PresentationStatus.ABANDONED

        settle = partial(
            self.root.runtime.settle_visible, writable=lambda: self.delivery.writable, redraw=redraw, profile=profile
        )
        if busy is None:
            return await settle()
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(busy.show_when_slow)
            settled = await settle()
            painted = await busy.close()
            tasks.cancel_scope.cancel()
        # `redraw` rebinds it.
        if painted and redrawn is not PresentationStatus.WRITTEN:  # pyright: ignore[reportUnnecessaryComparison]
            await busy.restore()
        return settled

    async def restore(
        self,
        through: deliver.EditHandle,
        *,
        source: int = 0,
        profile: OperationRecorder = NOOP_OPERATION,
    ) -> _Presentation:
        """Replace the renewal screen with the application's latest render through fresh authority."""
        candidate = await self.stage_loaded(profile=profile)
        return await self.present_live(candidate, _Update(through, source), profile=profile)

    # --- Refreshing --------------------------------------------------------------------

    async def flush(
        self,
        interaction: discord.Interaction,
        dispatch: _DispatchProfile | None = None,
        busy: _BusyPaint | None = None,
    ) -> PresentationStatus:
        """Apply pending state changes as an interaction edit, or just acknowledge.

        `busy` paints under the render lock this flush holds, while a slow load keeps the
        screen unchanged.
        """
        if dispatch is not None:
            with dispatch.operation.span("flush"):
                return await self._flush(interaction, dispatch.operation, dispatch, busy)
        with self.root.profiler.operation(
            OperationKind.DELIVERY, name="flush", attributes={"message_root_id": self.root.id}
        ) as operation:
            try:
                presentation = await self._flush(interaction, operation, None)
            except Exception:
                operation.set_result(TraceResult(TraceStatus.FAILED, presentation=PresentationStatus.FAILED))
                raise
            status = TraceStatus.ABANDONED if presentation is PresentationStatus.ABANDONED else TraceStatus.COMPLETED
            operation.set_result(TraceResult(status, presentation=presentation))
            return presentation

    async def _flush(
        self,
        interaction: discord.Interaction,
        operation: OperationRecorder,
        dispatch: _DispatchProfile | None,
        busy: _BusyPaint | None = None,
    ) -> PresentationStatus:
        acknowledge = False
        presentation = PresentationStatus.NO_CHANGE
        async with self.rendering(operation, interaction=interaction, dispatch=dispatch):
            if self.root.finished:
                return PresentationStatus.ABANDONED
            if self.publication.status is MessageRootStatus.RENEWAL_ARMED:
                acknowledge = True
            if not self.publication.dirty:
                acknowledge = True
            elif self.publication.status is MessageRootStatus.ACTIVE:
                # A component cannot enter the tree without a state write, so a click that
                # changed nothing never reaches this at all.
                candidate = await self.stage_loaded(profile=operation, preflight=True)
                update = self.delivery.update_from(interaction, resumed=dispatch is not None and dispatch.resumed)
                presented = await self.present_live(candidate, update, profile=operation, busy=busy)
                presentation = presented.status
                if dispatch is not None and presented.interaction_written:
                    dispatch.acknowledge("interaction_write")
                # An edit through the standing handle still needs a click acknowledgement.
                acknowledge = not presented.interaction_written
        if acknowledge:
            await _acknowledge(interaction, profile=dispatch, source="flush")
            if presentation is PresentationStatus.NO_CHANGE:
                presentation = PresentationStatus.ACKNOWLEDGED
        return presentation

    async def refresh(
        self,
        *,
        links: Sequence[TraceLink] = (),
        reuse_committed: bool = False,
    ) -> PresentationStatus:
        """Render pending state through the standing handle; see `MessageRoot.refresh`."""
        root = self.root
        component = type(root.component)
        name = f"{component.__module__}.{component.__qualname__}"
        with root.profiler.operation(
            OperationKind.REFRESH, name=name, attributes={"message_root_id": root.id}, links=links
        ) as profile:
            async with self.rendering(profile):
                if root.finished:
                    profile.set_result(TraceResult(TraceStatus.ABANDONED, presentation=PresentationStatus.ABANDONED))
                    return PresentationStatus.ABANDONED
                armed = await self._apply_expiry_arm(profile)
                if armed is not None:
                    status = TraceStatus.ABANDONED if armed is PresentationStatus.ABANDONED else TraceStatus.COMPLETED
                    profile.set_result(TraceResult(status, presentation=armed))
                    return armed
                if self.publication.status is MessageRootStatus.RENEWAL_ARMED:
                    profile.set_result(TraceResult(TraceStatus.COMPLETED, presentation=PresentationStatus.NO_CHANGE))
                    return PresentationStatus.NO_CHANGE
                if not self.delivery.writable:
                    self.publication.mark_dirty()
                    profile.set_result(TraceResult(TraceStatus.ABANDONED, presentation=PresentationStatus.ABANDONED))
                    return PresentationStatus.ABANDONED
                candidate = await self.stage_loaded(
                    profile=profile,
                    preflight=True,
                    reuse_committed=reuse_committed,
                )
                try:
                    presented = await self.present_live(candidate, _Update(), profile=profile)
                except Exception:
                    profile.set_result(TraceResult(TraceStatus.FAILED, presentation=PresentationStatus.FAILED))
                    raise
                status = (
                    TraceStatus.ABANDONED if presented.status is PresentationStatus.ABANDONED else TraceStatus.COMPLETED
                )
                if status is TraceStatus.ABANDONED:
                    logger.debug("mount %s has no live edit handle; render deferred", root.id)
                profile.set_result(TraceResult(status, presentation=presented.status))
                return presented.status
