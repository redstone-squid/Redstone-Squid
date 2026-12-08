"""Present a message root's component tree on its Discord messages.

The presenter owns everything that decides what Discord shows: the render lock, the
publication of each message, and the plan, draw, deliver, and settle steps between them.
Every presentation passes through `present`, which commits a delivered candidate or
discards one that could not be shown. Dispatch and the root's lifecycle call in here;
the presenter reads the root only for its public configuration and the views it wires.
"""

import asyncio
import logging
from collections.abc import AsyncGenerator, Callable, Generator, Sequence
from contextlib import ExitStack, asynccontextmanager, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import anyio

import discord
from squid_reactivity.operations import OperationExecution
from squid_reactivity.resources import AsyncBinding, PendingMode
from squid_reactivity.transactions import TransactionCommit
from squid_ui.authoring.semantic import Document, Status
from squid_ui.content.text import TextLike, resolve_text
from squid_ui.errors import LayoutInvariantError, LayoutSearchExhaustedError, UnsolvableLayoutError
from squid_ui.ext.discord import delivery as deliver
from squid_ui.ext.discord import live
from squid_ui.ext.discord.capabilities import DiscordAdapterCapability
from squid_ui.ext.discord.messages.candidates import (
    _Candidate,
    _DeliveryAttempt,
    _DeliveryReport,
    _DispatchProfile,
    _DrawnMessage,
    _MessagePlan,
    _PlanEnvironment,
    _PlannedRender,
    _RenewalBinding,
)
from squid_ui.ext.discord.messages.contracts import MessageAddress, MessageRootStatus, RenewEphemeral
from squid_ui.ext.discord.messages.payload import MessageMode
from squid_ui.ext.discord.messages.publication import _MessagePublication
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
from squid_ui.ext.discord.rendering.controls import RoutedItem, RoutedSelectItem
from squid_ui.ext.discord.rendering.pipeline import MountedRenderer, RenderedMessage
from squid_ui.ext.discord.rendering.v2 import V2Renderer
from squid_ui.ext.discord.target_types import DiscordTarget
from squid_ui.interactions import ActionBinding, PressEvent
from squid_ui.planning.planner import plan as plan_document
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
from squid_ui.runtime.async_bindings import async_render_policy
from squid_ui.runtime.loading import MAX_LOAD_PASSES, settle_bindings
from squid_ui.runtime.owner import RenderCandidate
from squid_ui.runtime.tree import ComponentTree

if TYPE_CHECKING:
    from squid_ui.ext.discord.messages.root import AnyMessageRoot

logger = logging.getLogger(__name__)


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


def _sole_error(group: BaseExceptionGroup[Any]) -> Exception | None:
    """The one ordinary exception `group` holds, or `None` if it holds anything else."""
    leaves: list[BaseException] = []
    stack: list[BaseException] = list(group.exceptions)
    while stack:
        error = stack.pop()
        if isinstance(error, BaseExceptionGroup):
            stack.extend(error.exceptions)
        else:
            leaves.append(error)
    if len(leaves) == 1 and isinstance(leaves[0], Exception):
        return leaves[0]
    return None


@contextmanager
def _unwrapped() -> Generator[None]:
    """Let a task group's lone failure through as itself.

    anyio wraps even a single exception, and error routing downstream of a mount is
    `isinstance`-based: a host that answers `AccountNotFoundError` with its own wording would
    show the generic crash card instead. Several failures at once stay a group, which a caller
    branching on type should catch with `except*`.
    """
    try:
        yield
    except BaseExceptionGroup as group:
        if (sole := _sole_error(group)) is not None:
            raise sole from None
        raise


async def _acknowledge(
    interaction: discord.Interaction,
    *,
    profile: _DispatchProfile | None = None,
    source: str = "framework",
) -> bool:
    """Defer an unanswered interaction, reporting whether this call answered it."""
    deferred = False
    if not interaction.response.is_done():
        try:
            await interaction.response.defer()
        except discord.InteractionResponded:
            pass
        except discord.HTTPException as error:
            # Discord can accept an in-flight handler response before discord.py
            # marks it done. Losing that race must not cancel the handler's task group.
            if error.code != 40060:
                raise
        else:
            deferred = True
    if profile is not None:
        profile.acknowledge(source if deferred else "action")
    return deferred


_SETTLING: ContextVar[object | None] = ContextVar("squid_ui.ext.discord_settling_presenter", default=None)
"""The presenter whose own resource settlement is running; it redraws what it loads."""


@dataclass(frozen=True, slots=True)
class _Presentation:
    """What presenting one candidate did: its status, whether the interaction's own edit
    answered the press, and the result a first send's destination returned."""

    status: PresentationStatus
    interaction_written: bool = False
    sent: deliver.DeliveryResult | None = None


class _Presenter[RenderTargetT: DiscordTarget]:
    """Show one message root's component tree on Discord, one candidate generation at a time.

    Every operation that can replace what Discord shows holds `lock`. Handler execution
    stays outside it; only staged generations and terminal teardown serialize.
    """

    def __init__(
        self,
        root: AnyMessageRoot,
        binding: _DiscordBinding,
        *,
        active: float,
        committed: Callable[[], None],
        presented: Callable[[], None],
    ) -> None:
        self.root = root
        """The root whose configuration this presents and whose views dispatch back to it."""
        self._binding = binding
        self._presentation_values = tuple((var, var.get()) for var in root.config.presentation_variables)
        self.lock = asyncio.Lock()
        self.publication = _MessagePublication[RenderTargetT](
            root.id,
            root.runtime,
            environment=self.plan_environment,
            remaining_timeout=self.remaining_timeout,
            committed=committed,
            presented=presented,
            track=lambda: live.track(root),
        )
        # The initial send and each accepted click move this; unattended refreshes do not.
        self.active = active
        """When the root was last used, which its idle timeout counts from."""
        self.ephemeral: bool | None = None
        """Whether the delivered message is visible only to its recipient; None before delivery."""
        self.address: MessageAddress | None = None
        self._settlement_wake: asyncio.Event | None = None
        self._expiry_arm_requested: deliver.EditHandle | None = None
        self._document_tree: ComponentTree[RenderTargetT, Any] | None = None
        self._document_status: TextLike | None = None
        self._document: Document[RenderTargetT, Any] | None = None

    @property
    def settling(self) -> bool:
        """Whether this presenter's own resource settlement is the running code."""
        return _SETTLING.get() is self

    def mark_dirty(self) -> None:
        self.publication.mark_dirty()
        if self._settlement_wake is not None:
            self._settlement_wake.set()

    def note_action_commit(self, commit: TransactionCommit) -> None:
        # Direct subscriptions already invalidate every affected render cache. A write to
        # unrendered state still needs application commit hooks, including persistence,
        # even when the existing tree and visible generation can be reused.
        if commit.patches:
            self.publication.mark_behind()

    def chrome_text(self, text: TextLike) -> str:
        return resolve_text(text, self.root.localization).content

    # --- Timing and addresses ----------------------------------------------------------

    def remaining_timeout(self) -> float | None:
        if self.root.timeout is None:
            return None
        return max(0.0, self.root.timeout - (self.root.clock() - self.active))

    def touch(self, interaction: discord.Interaction | None = None) -> None:
        """Restart the idle timeout for a send or an accepted press."""
        self.active = self.root.clock()
        if interaction is not None and self.message_index(interaction) and self.publication.view is not None:
            # discord.py restarts a view's idle timer only for presses on that view, and
            # the first message's view is the one that times this root out.
            self.publication.view.timeout = self.remaining_timeout()

    def note_address(self, message: discord.Message | None) -> None:
        """Remember where the first message is, the first time Discord says.

        Coordinates never change for a given mount, so this is set once and kept. It reads
        only what a `Message` already carries, and a `None` from an interaction that has no
        message simply leaves the mount unlocated.
        """
        if message is None or self.address is not None:
            return
        self.publication.first.message_id = message.id
        self.address = MessageAddress(
            message_id=message.id,
            channel_id=message.channel.id,
            guild_id=None if message.guild is None else message.guild.id,
            jump_url=message.jump_url,
            ephemeral=bool(message.flags.ephemeral),
        )

    def message_index(self, interaction: discord.Interaction) -> int:
        """Which of the root's messages a press came from; 0 is the first."""
        message = interaction.message
        return self.publication.index_of(None if message is None else message.id)

    @staticmethod
    def source(interaction: discord.Interaction, *, resumed: bool) -> deliver.EditHandle | None:
        """The handle a dispatch may write the message it came from through, if any.

        A resumed press has none. Its interaction came from the panel but has already spent
        its response on the question, so `handle_from` refuses it anyway -- this states the
        rule as the mount's own rather than leaving it to what the presenter happened to do
        with the interaction.
        """
        return None if resumed else deliver.handle_from(interaction)

    def renew(self, interaction: discord.Interaction, *, resumed: bool = False) -> None:
        """Trade up to the credentials this click carries, for the message it came from.

        The bot's own never expire, so a message holding them keeps them. Anything else is
        worth replacing: each interaction resets the clock, so a mount in use stays writable
        even when its message was only ever writable through the interaction that sent it.

        A resumed press trades nothing: taking the handle would re-address the mount to
        wherever the question was answered, permanently, and outlive the press that did it.
        """
        fresher = self.source(interaction, resumed=resumed)
        if fresher is not None:
            self.publication.messages[self.message_index(interaction)].renew(fresher)

    async def adopt(self, handle: deliver.EditHandle) -> None:
        """Retain fresh edit authority for the first message; see `MessageRoot.adopt_handle`."""
        async with self.rendering():
            if self.root.finished:
                message = f"mount {self.root.id} has already finished"
                raise RuntimeError(message)
            if handle.expired():
                message = "cannot adopt an expired edit handle"
                raise deliver.StaleHandleError(message)
            if not self.publication.first.adopt(handle):
                return
            if handle.permanent:
                self.ephemeral = False
            if self.publication.status is MessageRootStatus.RENEWAL_ARMED:
                await self.restore(handle)

    # --- Expiry ------------------------------------------------------------------------

    def wall_clock(self) -> datetime:
        """The scheduler's clock, which tests drive to reach expiry deterministically."""
        return datetime.now(UTC) if self.root.scheduler is None else self.root.scheduler.clock()

    def queue_expiry_arm(self, handle: deliver.EditHandle) -> None:
        """Retain the handle identity a scheduler wants rechecked under the render lock."""
        self._expiry_arm_requested = handle

    def should_arm_expiry(self, handle: deliver.EditHandle, now: datetime) -> bool:
        """Whether current delivery and timeout facts permit this handle's policy UI."""
        policy = self.root.expiry
        if (
            policy is None
            or self.root.finished
            or self.publication.status is not MessageRootStatus.ACTIVE
            or self.publication.plan is None
            or handle is not self.publication.first.handle
            or handle.permanent
            or handle.expires_at is None
            or (isinstance(policy, RenewEphemeral) and self.ephemeral is not True)
        ):
            return False
        remaining = (handle.expires_at - now).total_seconds()
        timeout = self.remaining_timeout()
        return remaining <= policy.warning and (timeout is None or timeout > remaining)

    async def _apply_expiry_arm(self, profile: OperationRecorder) -> PresentationStatus | None:
        """Apply queued policy UI, returning a status when renewal consumed the refresh."""
        requested = self._expiry_arm_requested
        self._expiry_arm_requested = None
        if requested is None:
            return None
        now = self.wall_clock()
        if not self.should_arm_expiry(requested, now) or requested.expired():
            return None
        if isinstance(self.root.expiry, RenewEphemeral):
            candidate = self.draw(self.plan_renewal(), profile=profile)
            presented = await self.present(candidate, files=False, profile=profile)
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

    def stage(self, *, disabled: bool = False) -> _Candidate[RenderTargetT]:
        """Render and draw one candidate generation, publishing none of it.

        Runs no `on_load`, because it cannot: the paths that can await one stage through
        `stage_loaded`, and the terminal and stage-only paths deliberately do not.
        """
        if self.publication.pending is not None:
            message = "a delivery candidate is already staged"
            raise RuntimeError(message)
        runtime = self.root.runtime
        render = runtime.prepare(terminal=self.root.finished)
        try:
            candidate = self.draw(self.plan_tree(render), disabled=disabled)
        except BaseException:
            runtime.discard(render)
            raise
        self.publication.stage_only(candidate)
        return candidate

    def stage_terminal(self) -> _Candidate[RenderTargetT]:
        """Stage the disabled view a closing root leaves behind, replacing any staged render."""
        self.publication.supersede()
        if self.publication.status is MessageRootStatus.RENEWAL_ARMED:
            return self.draw(self.plan_renewal(), disabled=True)
        return self.stage(disabled=True)

    def _document_for(self, tree: ComponentTree[RenderTargetT, Any]) -> Document[RenderTargetT, Any]:
        """Build the authored document once for an identical runtime tree and status."""
        status = self.root.status
        if tree is self._document_tree and status == self._document_status and self._document is not None:
            return self._document
        nodes = tree.nodes if status is None else (*tree.nodes, Status(status))
        document = Document(nodes, tree.assets, tree.document_key)
        self._document_tree = tree
        self._document_status = status
        self._document = document
        return document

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
        anchors: tuple[str | None, ...] = ()
        with profile.span("planner") as planner_span:
            try:
                if root.max_messages > 1:
                    spread = plan_spread(
                        self._document_for(tree),
                        PlanRequest(
                            target=root.target,
                            chrome=root.config.chrome,
                            localization=root.localization,
                            palette=root.palette,
                            strict=root.strict,
                            nav=root.nav,
                            session=root.presentation,
                        ),
                        max_messages=root.max_messages,
                        retained=self.publication.anchors,
                        cache=self.publication.plans.hints,
                        snapshot=self.publication.plans.exact,
                    )
                    result, *rest = spread.messages
                    later, anchors = tuple(rest), spread.anchors
                    session_updates = (
                        *(update for message in spread.messages for update in message.session_updates),
                        *spread.session_updates,
                    )
                else:
                    result = plan_document(
                        self._document_for(tree),
                        target=root.target,
                        chrome=root.config.chrome,
                        localization=root.localization,
                        palette=root.palette,
                        strict=root.strict,
                        nav=root.nav,
                        session=root.presentation,
                        cache=self.publication.plans.hints,
                        snapshot=self.publication.plans.exact,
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
                    timeout = self.remaining_timeout() if index == 0 else None
                    presentation = self._renderer(timeout).draw(message.plan.scene, plan=message.plan, wire=wiring)
                    rendered = RenderedMessage(presentation, message.plan)
                    view = rendered.payload.view
                    if not isinstance(view, MountedView | ClassicMountedView):
                        error = "mounted Discord renderer returned the wrong view type"
                        raise TypeError(error)
                    cleanup.callback(view.stop)
                    if disabled:
                        _disable_controls(view)
                    drawn.append(_DrawnMessage(message, view, rendered))
            if wiring.keys != planned.handlers.keys() or drawn[0].rendered.assets != planned.assets:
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

        label = root.chrome.continue_session if policy.label is None else self.chrome_text(policy.label)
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
            cache=self.publication.plans.hints,
            snapshot=self.publication.plans.exact,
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
        *,
        through: deliver.EditHandle | None,
        source: int,
    ) -> deliver.EditHandle | None:
        """Draw the first message's confirmed scene with its existing control IDs.

        A busy paint applies `pending` to the pressed button and disables all controls.
        The restore draws the original controls. Both use the confirmed scene because
        the handler may still have a transaction open. `source` is the message `through`
        addresses.
        """
        async with self.rendering():
            if self.root.finished:
                return None
            plan = self.publication.repaint_plan()
            if plan is None:
                return None
            if through is not None and source != 0:
                # The press came from a later message. Painting the first message's scene
                # through its handle would put that scene on the wrong message.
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
            return await self.publication.first.write(presentation, keep_attachments=True, through=through)

    # --- Loading and presenting --------------------------------------------------------

    @contextmanager
    def scope(self) -> Generator[None]:
        """Bind the presentation variables captured when the root was constructed."""
        with ExitStack() as bindings:
            for variable, value in self._presentation_values:
                bindings.enter_context(variable.set(value))
            yield

    @asynccontextmanager
    async def rendering(self, profile: OperationRecorder = NOOP_OPERATION) -> AsyncGenerator[None]:
        """Hold the render lock for delivery, then wait for service cleanup.

        Cleanup can render again, so release the lock before waiting for it.
        """
        with profile.span("render_lock"):
            await self.lock.acquire()
        try:
            with self.scope():
                yield
        finally:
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
        # Error routing downstream of a mount is isinstance-based, so a lone load failure
        # must escape the preparation task group as itself.
        with _unwrapped():
            render = await runtime.load(reuse_committed=reuse_committed, profile=profile)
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

    @asynccontextmanager
    async def prepare_delivery_reads(self, candidate: _Candidate[RenderTargetT]) -> AsyncGenerator[None]:
        """Overlap opted-in reads with a message write. Publication still follows delivery."""
        if candidate.drawn is None:
            yield
            return
        with ExitStack() as reservations:
            reads = []
            for binding in candidate.tree.async_bindings:
                if isinstance(binding, OperationExecution) and binding.preparation is not None and binding.pending:
                    fetch = reservations.enter_context(binding.preparation.reserve())
                    if fetch is not None:
                        reads.append(fetch)
            if not reads:
                yield
                return
            with _unwrapped():
                async with anyio.create_task_group() as tasks:
                    for fetch in reads:
                        tasks.start_soon(fetch)
                    try:
                        yield
                    finally:
                        tasks.cancel_scope.cancel()

    async def settle_visible(
        self,
        committed: _Candidate[RenderTargetT],
        *,
        through: deliver.EditHandle | None = None,
        source: int = 0,
        profile: OperationRecorder = NOOP_OPERATION,
    ) -> None:
        """Advance explicit async bindings through progress and terminal paints."""
        if self.publication.status is MessageRootStatus.RENEWAL_ARMED:
            return
        runtime = self.root.runtime
        candidate = committed
        for pass_index in range(MAX_LOAD_PASSES):
            bindings = candidate.tree.pending_bindings(PendingMode.EXPLICIT)
            if not bindings or runtime.dirty:
                return
            wake = asyncio.Event()
            done = asyncio.Event()
            handle = self.publication.first.handle
            delivery_open = handle is not None and not handle.expired()
            if not delivery_open:
                bindings = tuple(
                    binding for binding in bindings if async_render_policy(binding).settle_without_delivery
                )
                if not bindings:
                    self.publication.mark_dirty()
                    return

            async def settle(
                current_bindings: tuple[AsyncBinding[object], ...] = bindings,
                current_done: asyncio.Event = done,
                current_wake: asyncio.Event = wake,
            ) -> None:
                token = _SETTLING.set(self)
                try:
                    await settle_bindings(current_bindings)
                finally:
                    _SETTLING.reset(token)
                    current_done.set()
                    current_wake.set()

            async def reconcile(
                current_done: asyncio.Event = done,
                current_wake: asyncio.Event = wake,
                current_bindings: tuple[AsyncBinding[object], ...] = bindings,
            ) -> None:
                nonlocal candidate, delivery_open
                while True:
                    await current_wake.wait()
                    current_wake.clear()
                    live_progress = any(
                        async_render_policy(binding).reconcile_while_pending and binding.pending
                        for binding in current_bindings
                    )
                    while delivery_open and runtime.dirty and (current_done.is_set() or live_progress):
                        presented = await self._present_async_update(through=through, source=source, profile=profile)
                        if presented is None:
                            delivery_open = False
                            break
                        candidate = presented
                    if current_done.is_set():
                        return

            self._settlement_wake = wake
            try:
                with profile.span("resource_settle.visible", attributes={"count": len(bindings), "pass": pass_index}):
                    async with anyio.create_task_group() as tasks:
                        tasks.start_soon(settle)
                        tasks.start_soon(reconcile)
            finally:
                self._settlement_wake = None
            if not delivery_open:
                return
        self.publication.mark_dirty()
        logger.error(
            "mount %s: explicit async bindings did not settle in %s passes",
            self.root.id,
            MAX_LOAD_PASSES,
        )

    async def _present_async_update(
        self,
        *,
        through: deliver.EditHandle | None,
        source: int,
        profile: OperationRecorder,
    ) -> _Candidate[RenderTargetT] | None:
        """Present the latest coalesced status of async bindings, if it changed the scene."""
        try:
            candidate = await self.stage_loaded(profile=profile, preflight=True)
            presented = await self.present(candidate, through=through, source=source, profile=profile)
        except Exception:
            logger.exception("mount %s could not deliver an async binding update", self.root.id)
            return None
        return None if presented.status is PresentationStatus.ABANDONED else candidate

    async def present(
        self,
        candidate: _Candidate[RenderTargetT],
        *,
        profile: OperationRecorder,
        destination: deliver.MessageDestination | None = None,
        through: deliver.EditHandle | None = None,
        source: int = 0,
        interaction: discord.Interaction | None = None,
        files: bool = True,
        everything: bool = False,
        commit: bool = True,
    ) -> _Presentation:
        """Show a candidate on Discord, then commit it or discard it.

        Every presentation goes through here: a first send through `destination`, redraws
        through `through` or standing authority, the renewal screen, and the terminal edit,
        which passes `commit=False` because a finished root adopts nothing. An undrawn
        candidate needs no write and only commits application state. A destination that
        abandons, or a write that no authority could make, discards the candidate and
        reports ABANDONED; any other failure discards it and propagates.
        """
        with self.publication.attempt(candidate):
            if candidate.drawn is None:
                with profile.span("suppress"):
                    self.publication.suppress(candidate, profile)
                return _Presentation(PresentationStatus.UNCHANGED)
            try:
                report = await self._deliver(
                    candidate,
                    destination=destination,
                    through=through,
                    source=source,
                    interaction=interaction,
                    files=files,
                    everything=everything,
                    profile=profile,
                )
            except deliver.DeliveryAbandoned:
                logger.debug("mount %s was not delivered: the message_destination abandoned it", self.root.id)
                report = _DeliveryReport(committable=False, written=frozenset(), interaction_written=False)
            except Exception:
                with profile.span("rollback"):
                    self.publication.discard(candidate)
                raise
            if not report.committable:
                with profile.span("rollback"):
                    self.publication.discard(candidate)
                return _Presentation(PresentationStatus.ABANDONED)
            if commit:
                with profile.span("commit"):
                    self.publication.commit(candidate, report)
            return _Presentation(PresentationStatus.WRITTEN, report.interaction_written, report.sent)

    async def present_update(
        self,
        candidate: _Candidate[RenderTargetT],
        *,
        through: deliver.EditHandle | None = None,
        source: int = 0,
        interaction: discord.Interaction | None = None,
        profile: OperationRecorder,
    ) -> _Presentation:
        async with self.prepare_delivery_reads(candidate):
            presented = await self.present(
                candidate, through=through, source=source, interaction=interaction, profile=profile
            )
            if presented.status is not PresentationStatus.ABANDONED:
                await self.settle_visible(candidate, through=through, source=source, profile=profile)
            return presented

    async def restore(
        self, through: deliver.EditHandle, *, source: int = 0, profile: OperationRecorder = NOOP_OPERATION
    ) -> _Presentation:
        """Replace the renewal screen with the application's latest render through fresh authority."""
        candidate = await self.stage_loaded(profile=profile)
        return await self.present_update(candidate, through=through, source=source, profile=profile)

    async def _deliver(
        self,
        candidate: _Candidate[RenderTargetT],
        *,
        destination: deliver.MessageDestination | None,
        through: deliver.EditHandle | None,
        source: int,
        interaction: discord.Interaction | None,
        files: bool,
        everything: bool,
        profile: OperationRecorder,
    ) -> _DeliveryReport:
        """Write a drawn candidate's messages, and report which were written or missed.

        A first send writes message 0 through `destination`; later writes use `through`,
        which addresses message `source`, before the message's standing authority.
        `files=False` leaves the messages' attachments alone: a terminal disable-edit changes
        only the controls, and an empty asset set would otherwise strip them.

        A single message is committable only if it was written. A spread is committable
        even when no message could be reached: the commit then records each missed message
        as stale. Rolling back instead would leave the reachable messages unable to act,
        because every later press would find the root behind its state and only try the
        same repaint again. `everything` writes every message regardless, for the terminal
        edit whose disabled controls look like the live scene.

        An interrupted attempt records completed writes and marks the in-flight write
        uncertain so publication can repair affected messages.
        """
        drawn = candidate.drawn
        assert drawn is not None
        publication = self.publication
        keep_attachments = not files
        with publication.delivery(candidate) as attempt:
            if destination is not None:
                destination_type = f"{type(destination).__module__}.{type(destination).__qualname__}"
                with profile.span("discord_write", attributes={"message_destination": destination_type}):
                    sent = await destination(drawn[0].payload)
                publication.first.take(sent)
                publication.follow_up = sent.follow_up
                self.ephemeral = sent.ephemeral
                self.note_address(sent.message)
                attempt.written.add(0)
                await self._send_unsent(candidate, attempt, interaction=None)
                return _DeliveryReport(
                    committable=True,
                    written=frozenset(attempt.written),
                    interaction_written=False,
                    missed=frozenset(range(len(drawn))) - attempt.written,
                    sent=sent,
                )
            if not publication.needs_spread_delivery(candidate, max_messages=self.root.max_messages):
                attempt.writing = 0
                handle = await publication.first.write(
                    drawn[0].payload, keep_attachments=keep_attachments, through=through, profile=profile
                )
                attempt.completed(written=handle is not None)
                return _DeliveryReport(
                    committable=handle is not None,
                    written=frozenset(attempt.written),
                    interaction_written=handle is not None and handle is through,
                )
            # The message `through` addresses is written first, so the press is answered
            # before the slower edits. New messages are sent last: a follow-up needs the
            # interaction to have been answered, and is acknowledged here when no write did so.
            needed = (True,) * len(drawn) if everything else publication.needs_write(candidate)
            answered = False
            for index in sorted(range(len(needed)), key=lambda index: index != source):
                if not needed[index] or index >= len(publication.messages) or not publication.messages[index].sent:
                    continue
                own = through if index == source else None
                if own is None and interaction is not None:
                    # A different message's webhook edit cannot answer this click. Do not
                    # leave its acknowledgement waiting for that network request to finish.
                    await _acknowledge(interaction)
                attempt.writing = index
                handle = await publication.messages[index].write(
                    drawn[index].payload, keep_attachments=keep_attachments, through=own, profile=profile
                )
                attempt.completed(written=handle is not None)
                answered = answered or (handle is not None and handle is through)
            await self._send_unsent(candidate, attempt, interaction=interaction)
            await publication.trim(len(drawn))
            return _DeliveryReport(
                committable=True,
                written=frozenset(attempt.written),
                interaction_written=answered,
                missed=frozenset(
                    index for index, required in enumerate(needed) if required and index not in attempt.written
                ),
            )

    async def _send_unsent(
        self,
        candidate: _Candidate[RenderTargetT],
        attempt: _DeliveryAttempt,
        *,
        interaction: discord.Interaction | None,
    ) -> None:
        """Send the candidate's messages that Discord does not have yet, in reading order.

        A message that cannot be sent now is sent by the next press, and later messages wait
        for it so they keep their order.
        """
        drawn = candidate.drawn
        assert drawn is not None
        publication = self.publication
        start = next((index for index, message in enumerate(publication.messages) if not message.sent), None)
        for index in range(len(publication.messages) if start is None else max(start, 1), len(drawn)):
            destination = publication.follow_up
            if interaction is not None and not interaction.is_expired():
                if not interaction.response.is_done():
                    await _acknowledge(interaction)
                destination = deliver.respond_to(interaction, ephemeral=bool(self.ephemeral), wait=True)
            attempt.writing = index
            written = await publication.create(index, drawn[index].payload, destination)
            attempt.completed(written=written)
            if not written:
                break

    async def present_terminal(
        self,
        candidate: _Candidate[RenderTargetT] | None,
        *,
        delete: bool,
        retain_routed: bool,
        interaction: discord.Interaction | None,
    ) -> None:
        """Delete the messages, or show the closing root's terminal view without adopting it."""
        async with self.lock:
            try:
                if delete:
                    await self.publication.trim(0)
                elif candidate is not None:
                    if retain_routed:
                        for view in candidate.views:
                            children = (
                                view.walk_children() if isinstance(view, discord.ui.LayoutView) else view.children
                            )
                            for item in children:
                                target = item.item if isinstance(item, discord.ui.DynamicItem) else item
                                if isinstance(target, RoutedItem | RoutedSelectItem):
                                    target.disabled = False
                    through = None if interaction is None else deliver.handle_from(interaction)
                    presented = await self.present(
                        candidate,
                        through=through,
                        source=0 if interaction is None else self.message_index(interaction),
                        files=False,
                        everything=True,
                        commit=False,
                        profile=NOOP_OPERATION,
                    )
                    if interaction is not None and not presented.interaction_written:
                        await _acknowledge(interaction)
            except discord.NotFound:
                pass

    def stop(self) -> None:
        """Forget queued expiry UI and stop every message's view, once the root has closed."""
        self._expiry_arm_requested = None
        self.publication.close()

    # --- Refreshing --------------------------------------------------------------------

    async def flush(
        self, interaction: discord.Interaction, dispatch: _DispatchProfile | None = None
    ) -> PresentationStatus:
        """Apply pending state changes as an interaction edit, or just acknowledge."""
        if dispatch is not None:
            with dispatch.operation.span("flush"):
                return await self._flush(interaction, dispatch.operation, dispatch)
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
    ) -> PresentationStatus:
        acknowledge = False
        presentation = PresentationStatus.NO_CHANGE
        async with self.rendering(operation):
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
                through = self.source(interaction, resumed=dispatch is not None and dispatch.resumed)
                source = self.message_index(interaction)
                presented = await self.present_update(
                    candidate, through=through, source=source, interaction=interaction, profile=operation
                )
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
                handle = self.publication.first.handle
                if handle is None or handle.expired():
                    self.publication.mark_dirty()
                    profile.set_result(TraceResult(TraceStatus.ABANDONED, presentation=PresentationStatus.ABANDONED))
                    return PresentationStatus.ABANDONED
                candidate = await self.stage_loaded(
                    profile=profile,
                    preflight=True,
                    reuse_committed=reuse_committed,
                )
                try:
                    presented = await self.present_update(candidate, profile=profile)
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
