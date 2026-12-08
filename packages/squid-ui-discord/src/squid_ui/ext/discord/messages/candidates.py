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
from squid_ui.chrome import Chrome
from squid_ui.content.assets import Asset
from squid_ui.content.text import Localization, TextLike
from squid_ui.errors import LayoutInvariantError
from squid_ui.ext.discord import scene
from squid_ui.ext.discord.delivery import DeliveryResult
from squid_ui.ext.discord.messages.attachments import attachment_assets
from squid_ui.ext.discord.messages.payload import MessagePayload
from squid_ui.ext.discord.messages.wiring import AnyMountedView
from squid_ui.ext.discord.rendering.pipeline import RenderedMessage
from squid_ui.ext.discord.target_types import DiscordTarget
from squid_ui.interactions import ActionBinding, BusySpec
from squid_ui.interactions.forms import FormBinding, FormSpec
from squid_ui.palette import Palette
from squid_ui.planning.pagination.navigation import NavFactory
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
    from squid_ui.ext.discord.messages.presenter import _Presenter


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
    has_extension: bool

    @property
    def keys(self) -> frozenset[str]:
        return frozenset(self.bindings)

    @staticmethod
    def from_plan[PlanBodyT](plan: PlanResult[PlanBodyT]) -> _MessagePlan[PlanBodyT]:
        """Resolve only visible controls, rejecting scene references without bindings."""
        bindings: dict[str, ActionBinding] = {}

        has_extension = False

        def collect(node: scene.Node) -> None:
            nonlocal has_extension
            match node:
                case scene.Extension():
                    has_extension = True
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
        return _MessagePlan(plan, bindings, attachment_assets(plan), has_extension)

    def shows(self, other: _MessagePlan) -> bool:
        """Whether a message showing `other` already looks and responds like this one."""
        if self.assets != other.assets or self.bindings.keys() != other.bindings.keys():
            return False
        if self.plan.scene is other.plan.scene:
            return True
        left, right = self.plan.report.encoding, other.plan.report.encoding
        assert left is not None and right is not None
        # Extensions carry arbitrary JSON, where Python equality conflates true and 1.
        if self.has_extension or other.has_extension:
            return left.fingerprint == right.fingerprint
        if (fingerprint := left.cached_fingerprint) is not None and (previous := right.cached_fingerprint) is not None:
            return fingerprint == previous
        return self.plan.scene == other.plan.scene


@dataclass(frozen=True, slots=True)
class _DeliveryReport:
    """Which messages delivery wrote or missed, and whether it answered the press.

    Message 0 is the first message. A spread can be adopted even if no message was
    reachable, so publication can track stale messages for repair. `sent` is what a
    destination returned for a root's first send.
    """

    committable: bool
    written: frozenset[int]
    interaction_written: bool
    missed: frozenset[int] = frozenset()
    sent: DeliveryResult | None = None


@dataclass(slots=True)
class _DeliveryAttempt:
    """Writes we can account for even if an attempt exits before returning a report."""

    written: set[int] = field(default_factory=set)
    writing: int | None = None

    def completed(self, *, written: bool) -> None:
        if written:
            assert self.writing is not None
            self.written.add(self.writing)
        self.writing = None


@dataclass(slots=True)
class _PlannedRender[RenderTargetT: DiscordTarget]:
    """A planned generation: one plan per message, and what committing it would adopt.

    `render` is the component render it came from. The framework's renewal screen has
    none, because it replaces the first message without committing component state.
    """

    messages: tuple[_MessagePlan, ...]
    render: RenderCandidate[RenderTargetT] | None
    handlers: Mapping[str, ActionBinding]
    form_bindings: Mapping[str, FormBinding] = field(default_factory=dict)
    # Presentation writes this render earned; a failed delivery simply drops them.
    session_updates: tuple[SessionUpdate, ...] = ()
    anchors: tuple[str | None, ...] = ()
    """What starts each message after the first; see `squid_ui.planning.spread`."""

    @property
    def plan(self) -> PlanResult:
        return self.messages[0].plan

    @property
    def assets(self) -> tuple[Asset, ...]:
        return self.messages[0].assets


@dataclass(slots=True)
class _DrawnMessage:
    """One planned message drawn into a native view."""

    planned: _MessagePlan
    view: AnyMountedView
    rendered: RenderedMessage[Any, Any]

    @property
    def payload(self) -> MessagePayload:
        """The complete message the render built, in whichever mode the target chose."""
        return self.rendered.payload


@dataclass(slots=True)
class _Candidate[RenderTargetT: DiscordTarget]:
    """One staged generation, which becomes the root's state only when publication commits it.

    `drawn` holds one view per planned message. It is None when planning found that the
    live messages already show this plan, so committing it needs no Discord write. Every
    candidate owes exactly one commit or discard.
    """

    planned: _PlannedRender[RenderTargetT]
    drawn: tuple[_DrawnMessage, ...] | None = None
    generation: int = 0
    settled: bool = False

    @property
    def tree(self) -> ComponentTree[RenderTargetT, Any]:
        render = self.planned.render
        if render is None:
            message = "the renewal screen has no component tree"
            raise LayoutInvariantError(message)
        return render.tree

    @property
    def renewal(self) -> bool:
        """Whether this is the framework's renewal screen rather than an application render."""
        return self.planned.render is None

    @property
    def assets(self) -> tuple[Asset, ...]:
        return self.planned.assets

    @property
    def views(self) -> tuple[AnyMountedView, ...]:
        return () if self.drawn is None else tuple(message.view for message in self.drawn)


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
    flush's edit target, not the presenter's standing-handle trade-up, and not the address a
    mount without one would otherwise learn. The mount redraws where it already lives.
    """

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
        presenter: _Presenter[Any],
        key: str,
        busy: BusySpec,
        interaction: discord.Interaction,
        *,
        resumed: bool = False,
    ) -> None:
        self._presenter = presenter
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
        presenter = self._presenter
        async with self._lock:
            if self._closed or self._shown or presenter.root.finished:
                return
            pending = self._busy.pending
            label = presenter.chrome_text(presenter.root.chrome.working if pending is None else pending)
            source = presenter.source(self._interaction, resumed=self._resumed)
            wrote = await presenter.repaint(
                self._key, label, through=source, source=presenter.message_index(self._interaction)
            )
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
        presenter = self._presenter
        async with self._lock:
            if not self._shown or presenter.root.finished:
                return
            self._shown = False
            await presenter.repaint(
                None,
                None,
                through=presenter.source(self._interaction, resumed=self._resumed),
                source=presenter.message_index(self._interaction),
            )
