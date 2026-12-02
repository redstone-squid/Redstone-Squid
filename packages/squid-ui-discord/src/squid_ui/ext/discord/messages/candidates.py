"""What a message root stages before it commits: candidates, dispatch bookkeeping, busy paint.

A candidate is one staged render generation; it becomes the mount's state only when
committed, and every drawn candidate owes exactly one commit or rollback. The dispatch
profile and busy paint carry one action's operation-local facts through the same cycle.
"""

import asyncio
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import discord
from squid_ui.authoring.document import Asset
from squid_ui.chrome import Chrome
from squid_ui.content.text import Localization, TextLike
from squid_ui.errors import LayoutInvariantError
from squid_ui.ext.discord import scene
from squid_ui.ext.discord.messages.attachments import attachment_assets
from squid_ui.ext.discord.messages.payload import MessagePayload
from squid_ui.ext.discord.messages.wiring import AnyMountedView
from squid_ui.ext.discord.navigation_controls import NavFactory
from squid_ui.ext.discord.rendering.pipeline import RenderedMessage
from squid_ui.ext.discord.target_types import DiscordTarget
from squid_ui.interactions import ActionBinding, BusySpec
from squid_ui.interactions.forms import FormBinding, FormSpec
from squid_ui.palette import Palette
from squid_ui.planning.result import PlanResult
from squid_ui.planning.target import AnyTarget
from squid_ui.presentation_state import SessionUpdate
from squid_ui.profiling import (
    ActionStatus,
    DetachedSpanRecorder,
    DispatchDisposition,
    DispatchResult,
    GenerationDecision,
    OperationRecorder,
    PresentationStatus,
    TraceResult,
    TraceStatus,
)
from squid_ui.runtime.owner import RenderCandidate
from squid_ui.runtime.tree import ComponentTree

if TYPE_CHECKING:
    from squid_ui.ext.discord.messages.root import AnyMessageRoot


@dataclass(frozen=True, slots=True)
class _SubmitBinding(ActionBinding):
    """A form submission's binding, carrying the schema its values must be parsed against."""

    spec: FormSpec | None = None
    unavailable: TextLike | None = None


@dataclass(frozen=True, slots=True)
class _RenewalBinding(ActionBinding):
    """Framework lifecycle action kept out of application dispatch policy."""


@dataclass(frozen=True, slots=True)
class _MessagePlan[BodyT = scene.Body]:
    """One message's scene, visible action bindings, and upload assets."""

    plan: PlanResult[BodyT]
    bindings: Mapping[str, ActionBinding]
    assets: tuple[Asset, ...]

    @property
    def keys(self) -> frozenset[str]:
        return frozenset(self.bindings)

    @staticmethod
    def from_plan[PlanBodyT](plan: PlanResult[PlanBodyT]) -> _MessagePlan[PlanBodyT]:
        """Resolve only visible controls, rejecting scene references without bindings."""
        bindings: dict[str, ActionBinding] = {}

        def collect(node: scene.Node) -> None:
            match node:
                case scene.Button(action=key) | scene.Select(action=key) | scene.EntitySelect(action=key):
                    binding = plan.bindings.get(key)
                    if binding is None:
                        message = f"scene action {key!r} has no binding"
                        raise LayoutInvariantError(message)
                    bindings[key] = binding
                case scene.Row(items=children) | scene.Panel(children=children):
                    for child in children:
                        collect(child)
                case scene.Section(accessory=accessory):
                    collect(accessory)

        match plan.scene.body:
            case scene.ComponentsV2(children=children):
                for child in children:
                    collect(child)
            case scene.ClassicMessage(rows=rows):
                for row in rows:
                    for control in row.controls:
                        collect(control)
            case _:
                message = "a Discord message plan requires a classic or Components V2 scene"
                raise LayoutInvariantError(message)
        return _MessagePlan(plan, bindings, attachment_assets(plan))

    def shows(self, other: _MessagePlan) -> bool:
        """Whether a message showing `other` already looks and responds like this one."""
        return (
            self.plan.report.scene_fingerprint == other.plan.report.scene_fingerprint
            and self.assets == other.assets
            and self.keys == other.keys
        )


@dataclass(frozen=True, slots=True)
class _DeliveryReport:
    """Which messages delivery wrote or missed, and whether it answered the press.

    Message 0 is the primary. A spread can be adopted even if no message was
    reachable, so publication can track stale messages for repair.
    """

    committable: bool
    written: frozenset[int]
    interaction_written: bool
    missed: frozenset[int] = frozenset()

    @classmethod
    def sent(cls, count: int, *, total: int) -> _DeliveryReport:
        """Record a primary send and the consecutive follow-ups that succeeded."""
        return cls(
            committable=True,
            written=frozenset(range(count)),
            interaction_written=False,
            missed=frozenset(range(count, total)),
        )


@dataclass(slots=True)
class _DeliveryAttempt:
    """Writes we can account for even if an attempt exits before returning a report."""

    written: set[int] = field(default_factory=set)
    writing: int | None = None
    trimmed_to: int | None = None

    def completed(self, *, written: bool) -> None:
        if written:
            assert self.writing is not None
            self.written.add(self.writing)
        self.writing = None


@dataclass(slots=True)
class _DrawnContinuation:
    """A planned continuation drawn into a view."""

    planned: _MessagePlan
    view: AnyMountedView
    rendered: RenderedMessage[Any, Any]

    @property
    def payload(self) -> MessagePayload:
        return self.rendered.payload


@dataclass(slots=True)
class _Candidate[RenderTargetT: DiscordTarget]:
    """One staged render generation, which becomes the mount's state only when committed."""

    view: AnyMountedView
    rendered: RenderedMessage[Any, Any]
    render: RenderCandidate[RenderTargetT]
    handlers: dict[str, ActionBinding]
    form_bindings: Mapping[str, FormBinding]
    generation: int
    primary: _MessagePlan
    # Presentation writes this render earned; a failed delivery simply drops them.
    session_updates: tuple[SessionUpdate, ...]
    continuations: tuple[_DrawnContinuation, ...] = ()
    anchors: tuple[str | None, ...] = ()
    """What starts each continuation; see `squid_ui.planning.spread`."""

    @property
    def tree(self) -> ComponentTree[RenderTargetT, Any]:
        return self.render.tree

    @property
    def settled(self) -> bool:
        return self.render.settled

    @property
    def planned_continuations(self) -> tuple[_MessagePlan, ...]:
        return tuple(continuation.planned for continuation in self.continuations)

    @property
    def assets(self) -> tuple[Asset, ...]:
        return self.primary.assets

    @property
    def payload(self) -> MessagePayload:
        """The complete message this render delivers to.

        The render already built it, in whichever mode the target chose. A message root does
        not reassemble one, because doing so would be a second place that has to know what
        each mode is allowed to carry.
        """
        return self.rendered.payload

    @property
    def plan(self) -> PlanResult:
        return self.rendered.plan


@dataclass(slots=True)
class _PlannedCandidate[RenderTargetT: DiscordTarget]:
    """A staged application render whose visible identity was checked before drawing."""

    primary: _MessagePlan
    render: RenderCandidate[RenderTargetT]
    handlers: dict[str, ActionBinding]
    form_bindings: Mapping[str, FormBinding]
    session_updates: tuple[SessionUpdate, ...]
    continuations: tuple[_MessagePlan, ...] = ()
    anchors: tuple[str | None, ...] = ()

    @property
    def plan(self) -> PlanResult:
        return self.primary.plan

    @property
    def assets(self) -> tuple[Asset, ...]:
        return self.primary.assets

    @property
    def tree(self) -> ComponentTree[RenderTargetT, Any]:
        return self.render.tree

    @property
    def settled(self) -> bool:
        return self.render.settled

    @property
    def planned_continuations(self) -> tuple[_MessagePlan, ...]:
        return self.continuations


type _ApplicationCandidate[RenderTargetT: DiscordTarget] = _Candidate[RenderTargetT] | _PlannedCandidate[RenderTargetT]


@dataclass(frozen=True, slots=True)
class _PlanEnvironment:
    """Every mutable owner input not carried by a component tree."""

    target: AnyTarget
    chrome: Chrome
    localization: Localization
    palette: Palette
    strict: bool
    nav: NavFactory
    status: TextLike | None
    presentation_revision: int


def _drawn[RenderTargetT: DiscordTarget](
    candidate: _ApplicationCandidate[RenderTargetT],
) -> _Candidate[RenderTargetT]:
    if not isinstance(candidate, _Candidate):
        message = "an undrawn preflight candidate did not match the live scene"
        raise LayoutInvariantError(message)
    return candidate


@dataclass(slots=True)
class _LifecycleCandidate:
    """A framework-owned visible generation that commits no component runtime state."""

    view: AnyMountedView
    rendered: RenderedMessage[Any, Any]
    handlers: dict[str, ActionBinding]
    generation: int
    settled: bool = False

    @property
    def payload(self) -> MessagePayload:
        return self.rendered.payload


@dataclass(slots=True)
class _DispatchProfile:
    """Mutable operation-local facts frozen into a dispatch result at the terminal branch."""

    operation: OperationRecorder
    interaction: discord.Interaction
    generation: GenerationDecision
    acknowledgement: DetachedSpanRecorder
    action: ActionStatus = ActionStatus.NOT_RUN
    presentation: PresentationStatus = PresentationStatus.NOT_REQUIRED
    acknowledged: bool = False
    finished: bool = False
    resumed: bool = False
    """Whether an approved challenge started this press, which decides what may be edited.

    A resumed press carries the interaction that asked the question, not one that came from
    this mount's message, so nothing in the dispatch may take a handle from it: not the
    flush's edit target, not `_renew`'s standing-handle trade-up, and not the address a
    mount without one would otherwise learn. The mount redraws where it already lives.
    """

    def decide_generation(self, active: int, *, rebased: bool = False) -> None:
        self.generation = GenerationDecision(self.generation.submitted, active, rebased)

    def acknowledge(self, source: str) -> None:
        if not self.acknowledged and self.interaction.response.is_done():
            self.acknowledged = True
            self.acknowledgement.set_attribute("source", source)
            self.acknowledgement.finish()

    def finish(self, disposition: DispatchDisposition, error: Exception | None = None) -> None:
        """End this dispatch profile with its terminal disposition."""
        if self.finished:
            return
        self.finished = True
        self.operation.increment("dispatch.rebased", int(self.generation.rebased))
        self.acknowledge("action")
        # Both challenge dispositions fall through to COMPLETED, which is right: asking a
        # question and being told no are results, not failures.
        status = (
            TraceStatus.CANCELLED
            if disposition is DispatchDisposition.CANCELLED
            else TraceStatus.FAILED
            if disposition
            in {
                DispatchDisposition.ACCESS_FAILED,
                DispatchDisposition.GUARD_FAILED,
                DispatchDisposition.ACTION_FAILED,
                DispatchDisposition.DELIVERY_FAILED,
            }
            else TraceStatus.COMPLETED
        )
        detail = None if error is None else f"{type(error).__module__}.{type(error).__qualname__}"
        self.operation.set_result(
            TraceResult(
                status,
                detail,
                DispatchResult(disposition, self.action, self.presentation, self.generation),
            )
        )


class _BusyPaint:
    """One action's interim "working" render, and the ordering between it and the flush.

    A delayed task paints while the handler runs, and the handler's return starts the
    final refresh, so the two race. They are ordered by this object's lock rather than by
    cancellation: `close()` waits out a paint already in flight and then latches, so a
    delayed paint that wakes late writes nothing over the final render. The separate
    acknowledgement watchdog remains free to defer while painting waits for delivery.
    """

    def __init__(
        self,
        message_root: AnyMessageRoot,
        key: str,
        busy: BusySpec,
        interaction: discord.Interaction,
        *,
        resumed: bool = False,
    ) -> None:
        self._root = message_root
        self._key = key
        self._busy = busy
        self._interaction = interaction
        self._resumed = resumed
        self._lock = asyncio.Lock()
        self._closed = False
        self._shown = False

    @property
    def shown(self) -> bool:
        """Whether an interim render is currently what the reader is looking at."""
        return self._shown

    async def show(self, profile: _DispatchProfile) -> None:
        """Relabel the pressed control and disable the panel, once."""
        async with self._lock:
            if self._closed or self._shown or self._root.finished:
                return
            pending = self._busy.pending
            label = self._root._chrome_text(self._root.chrome.working if pending is None else pending)
            source = self._root._source(self._interaction, resumed=self._resumed)
            wrote = await self._root._repaint(self._key, label, through=source)
            if wrote is None:
                # Nothing could write, so the click is still unanswered: the watchdog goes
                # on to defer it at the usual deadline.
                return
            self._shown = True
            if wrote is source:
                profile.acknowledge("busy")

    async def close(self) -> bool:
        """End this busy paint, preventing future writes and reporting if one is visible."""
        async with self._lock:
            self._closed = True
            return self._shown

    async def restore(self) -> None:
        """Put the committed scene back, live controls and all."""
        async with self._lock:
            if not self._shown or self._root.finished:
                return
            self._shown = False
            await self._root._repaint(None, None, through=self._root._source(self._interaction, resumed=self._resumed))
