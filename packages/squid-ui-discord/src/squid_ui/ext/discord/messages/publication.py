"""Own candidate settlement and the state published by a Discord message root.

Delivery stays with the root. Once it has a candidate, an attempt either publishes it
or discards its staged resources, including when delivery is cancelled. Application
commit settles before running component hooks: a hook failure cannot undo a delivered
tree. Renewal and terminal views never commit application component state.
"""

import logging
from collections.abc import Callable, Generator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, replace
from enum import Enum, auto
from typing import Any

from squid_ui.content.assets import Asset
from squid_ui.errors import LayoutInvariantError
from squid_ui.ext.discord.messages.candidates import (
    _ApplicationCandidate,
    _Candidate,
    _DeliveryAttempt,
    _DeliveryReport,
    _LifecycleCandidate,
    _MessagePlan,
    _PlanEnvironment,
    _PlannedCandidate,
)
from squid_ui.ext.discord.messages.contracts import MessageRootStatus
from squid_ui.ext.discord.messages.wiring import AnyMountedView
from squid_ui.ext.discord.target_types import DiscordTarget
from squid_ui.interactions import ActionBinding, ActionMode
from squid_ui.interactions.forms import FormBinding
from squid_ui.planning.caches import ExactPlanCache, PartitionHintCache
from squid_ui.planning.result import PlanResult
from squid_ui.profiling import NOOP_OPERATION, GenerationDecision, OperationRecorder
from squid_ui.runtime.owner import ComponentRuntime, RenderCandidate
from squid_ui.runtime.tree import ComponentTree

logger = logging.getLogger(__name__)

type _SettlementCandidate[RenderTargetT: DiscordTarget] = _ApplicationCandidate[RenderTargetT] | _LifecycleCandidate


@dataclass(frozen=True, slots=True)
class _AdoptedPlan[RenderTargetT: DiscordTarget]:
    """The application plan whose bindings and presentation updates are in force."""

    messages: tuple[_MessagePlan, ...]
    handlers: dict[str, ActionBinding]
    form_bindings: Mapping[str, FormBinding]
    tree: ComponentTree[RenderTargetT, Any]
    environment: _PlanEnvironment
    anchors: tuple[str | None, ...]


class _MessageStatus(Enum):
    CURRENT = auto()
    MISSED = auto()
    UNCERTAIN = auto()
    UNADOPTED = auto()


class _ControlDisposition(Enum):
    RUN = auto()
    STALE = auto()
    REFRESH = auto()


@dataclass(frozen=True, slots=True)
class _PublishedMessage:
    """The last confirmed display at one position and whether it needs repair."""

    confirmed: _MessagePlan | None = None
    view: AnyMountedView | None = None
    generation: int = 0
    status: _MessageStatus = _MessageStatus.CURRENT

    @property
    def needs_repair(self) -> bool:
        return self.status is not _MessageStatus.CURRENT

    def shows(self, planned: _MessagePlan) -> bool:
        return (
            not self.needs_repair
            and self.view is not None
            and self.confirmed is not None
            and planned.shows(self.confirmed)
        )


class _PlanCaches:
    """The planner caches one message root keeps between renders.

    `hints` remembers partition choices across documents. `exact` holds the committed
    plan, so an unchanged document and presentation revision skip planning entirely.
    """

    def __init__(self) -> None:
        self.hints = PartitionHintCache(32)
        self.exact: ExactPlanCache = ExactPlanCache()


class _MessagePublication[RenderTargetT: DiscordTarget]:
    """Track the adopted plan and each message's confirmed display.

    The root serializes attempts with its render lock. A spread can adopt an
    application plan even when some messages still show an earlier one. Check
    dispatch against the generation of the message that supplied the control.
    """

    def __init__(
        self,
        mount_id: str,
        runtime: ComponentRuntime[RenderTargetT],
        *,
        environment: Callable[[], _PlanEnvironment],
        remaining_timeout: Callable[[], float | None],
        committed: Callable[[], None],
        presented: Callable[[], None],
        track: Callable[[], None],
    ) -> None:
        self._mount_id = mount_id
        self._runtime = runtime
        self._environment = environment
        self._remaining_timeout = remaining_timeout
        self._committed = committed
        self._presented = presented
        self._track = track
        self.plans = _PlanCaches()
        self.status = MessageRootStatus.ACTIVE
        self._adopted: _AdoptedPlan[RenderTargetT] | None = None
        self.messages: tuple[_PublishedMessage, ...] = (_PublishedMessage(),)
        self.issued = 0
        self.pending: _Candidate[RenderTargetT] | None = None
        self.dirty = False
        self.suppressed = 0
        self._behind = False

    @property
    def view(self) -> AnyMountedView | None:
        return self.messages[0].view

    @property
    def generation(self) -> int:
        return self.messages[0].generation

    @property
    def continuations(self) -> tuple[_PublishedMessage, ...]:
        return self.messages[1:]

    @property
    def stale(self) -> frozenset[int]:
        return frozenset(index for index, message in enumerate(self.messages) if message.needs_repair)

    @property
    def plan(self) -> PlanResult | None:
        if self.status is MessageRootStatus.RENEWAL_ARMED:
            confirmed = self.messages[0].confirmed
            return None if confirmed is None else confirmed.plan
        return None if self._adopted is None else self._adopted.messages[0].plan

    @property
    def handlers(self) -> Mapping[str, ActionBinding]:
        if self.status is MessageRootStatus.RENEWAL_ARMED:
            confirmed = self.messages[0].confirmed
            return {} if confirmed is None else confirmed.bindings
        return {} if self._adopted is None else self._adopted.handlers

    @property
    def form_bindings(self) -> Mapping[str, FormBinding]:
        if self._adopted is None or self.status is MessageRootStatus.RENEWAL_ARMED:
            return {}
        return self._adopted.form_bindings

    @property
    def assets(self) -> tuple[Asset, ...]:
        confirmed = self.messages[0].confirmed
        return () if confirmed is None else confirmed.assets

    @property
    def anchors(self) -> tuple[str | None, ...]:
        return () if self._adopted is None else self._adopted.anchors

    def reuse_adopted(self, render: RenderCandidate[RenderTargetT]) -> _PlannedCandidate[RenderTargetT] | None:
        """Reuse the adopted layout while the render and every published message agree."""
        adopted = self._adopted
        if (
            adopted is None
            or render.tree is not adopted.tree
            or self.status is not MessageRootStatus.ACTIVE
            or adopted.environment != self._environment()
            or any(message.needs_repair for message in self.messages)
        ):
            return None
        return _PlannedCandidate(
            adopted.messages[0],
            render,
            adopted.handlers,
            adopted.form_bindings,
            (),
            adopted.messages[1:],
            adopted.anchors,
        )

    def repaint_plan(self) -> PlanResult | None:
        """Return the confirmed application scene that can keep its existing control IDs."""
        primary = self.messages[0]
        if self.status is MessageRootStatus.RENEWAL_ARMED or primary.confirmed is None or primary.needs_repair:
            return None
        return primary.confirmed.plan

    def message_generation(self, index: int) -> int:
        return self.messages[index].generation if 0 <= index < len(self.messages) else 0

    def check_control_source(self, index: int | None, generation: int | None) -> _ControlDisposition:
        """Check a mounted control before looking up its binding.

        An interrupted delivery can display a control before its plan is adopted.
        Refresh that message before dispatching any of its new controls.
        """
        if index is None:
            return _ControlDisposition.STALE
        if 0 <= index < len(self.messages):
            message = self.messages[index]
            if generation == message.generation and message.status is _MessageStatus.UNADOPTED:
                return _ControlDisposition.REFRESH
        return _ControlDisposition.RUN

    def decide_action(
        self,
        index: int,
        generation: int | None,
        *,
        mode: ActionMode,
        repair_message: int | None = None,
    ) -> tuple[_ControlDisposition, GenerationDecision]:
        """Check the current generation under the binding's action mode.

        Forms and screen results use the primary generation. Their interaction can
        still identify a different message that an exclusive action must repair.
        """
        active = self.message_generation(index)
        decision = GenerationDecision(generation, active)
        if repair_message is None:
            disposition = self.check_control_source(index, generation)
            if disposition is not _ControlDisposition.RUN:
                return disposition, decision
        outdated = generation is not None and generation != active
        if mode is ActionMode.EXCLUSIVE:
            if outdated:
                return _ControlDisposition.STALE, decision
            repair = index if repair_message is None else repair_message
            if self._behind or (0 <= repair < len(self.messages) and self.messages[repair].needs_repair):
                return _ControlDisposition.REFRESH, decision
        if mode is ActionMode.REBASE and outdated:
            decision = GenerationDecision(generation, active, rebased=True)
        return _ControlDisposition.RUN, decision

    def can_renew(self, binding: ActionBinding, generation: int | None) -> bool:
        """Check that the primary message still shows this renewal control."""
        return (
            self.status is MessageRootStatus.RENEWAL_ARMED
            and generation == self.generation
            and self.handlers.get(binding.key) is binding
        )

    def issue_generation(self) -> int:
        """Reserve control ids that will never be reused, even if delivery fails."""
        self.issued += 1
        return self.issued

    def mark_dirty(self) -> None:
        self.dirty = True

    def mark_behind(self) -> None:
        """Record an action commit whose state has yet to reach publication."""
        self.mark_dirty()
        self._behind = True

    def stage_only(self, candidate: _Candidate[RenderTargetT]) -> None:
        """Retain a synchronous test render until it is committed or superseded."""
        self.pending = candidate

    def supersede(self) -> None:
        if self.pending is not None:
            self.discard(self.pending)

    @contextmanager
    def attempt(self, candidate: _SettlementCandidate[RenderTargetT]) -> Generator[None]:
        """Discard an unsettled candidate on every exit, including cancellation."""
        try:
            yield
        finally:
            if not candidate.settled:
                self.discard(candidate)

    def _settle(self, candidate: _SettlementCandidate[RenderTargetT], ending: str) -> None:
        if candidate.settled:
            generation = "undrawn" if isinstance(candidate, _PlannedCandidate) else candidate.generation
            message = f"mount {self._mount_id}: candidate generation {generation} already settled, cannot {ending}"
            raise LayoutInvariantError(message)
        if isinstance(candidate, _LifecycleCandidate):
            candidate.settled = True
        if self.pending is candidate:
            self.pending = None

    def _commit_application(self, candidate: _ApplicationCandidate[RenderTargetT]) -> ExceptionGroup[Exception] | None:
        self._settle(candidate, "commit")
        self._behind = False
        presentation = self._runtime.presentation
        presentation.apply_updates(candidate.session_updates)
        self.plans.exact.commit(candidate.plan, presentation)
        plans = (candidate.plan, *(part.plan for part in candidate.planned_continuations))
        visible = (
            None
            if any(plan.visible_components is None for plan in plans)
            else {"$"}.union(*(plan.visible_components or frozenset() for plan in plans))
        )
        errors = self._runtime.commit(candidate.render, visible=visible, document=candidate.plan.query_document)
        self._adopted = _AdoptedPlan(
            (candidate.primary, *candidate.planned_continuations),
            candidate.handlers,
            candidate.form_bindings,
            candidate.tree,
            self._environment(),
            candidate.anchors,
        )
        self.dirty = self._runtime.dirty
        return errors

    def commit_presented(self, candidate: _Candidate[RenderTargetT], delivery: _DeliveryReport) -> None:
        """Adopt the plan and retain confirmed displays for messages it missed."""
        if not delivery.committable:
            message = "an abandoned delivery cannot be published"
            raise LayoutInvariantError(message)
        errors = self._commit_application(candidate)
        planned = (candidate.primary, *candidate.planned_continuations)
        views = (candidate.view, *(drawn.view for drawn in candidate.continuations))
        published: list[_PublishedMessage] = []
        for index, (plan, view) in enumerate(zip(planned, views, strict=True)):
            previous = self.messages[index] if index < len(self.messages) else _PublishedMessage()
            if index in delivery.written:
                if previous.view is not None and previous.view is not view:
                    previous.view.stop()
                published.append(_PublishedMessage(plan, view, candidate.generation))
            else:
                view.stop()
                status = _MessageStatus.MISSED if index in delivery.missed else _MessageStatus.CURRENT
                # A missed retry cannot resolve the display left by an interrupted write.
                if index in delivery.missed and previous.needs_repair:
                    status = previous.status
                published.append(replace(previous, status=status))
        for dropped in self.messages[len(planned) :]:
            if dropped.view is not None:
                dropped.view.stop()
        self.messages = tuple(published)
        if 0 in delivery.written:
            self.status = MessageRootStatus.ACTIVE
            candidate.view.timeout = self._remaining_timeout()
            self._track()
        if delivery.missed:
            self.dirty = True
        self._committed()
        self._presented()
        if errors is not None:
            raise errors

    def same_as_live(self, candidate: _ApplicationCandidate[RenderTargetT]) -> bool:
        """Whether the plan can use the existing views and control IDs."""
        planned = (candidate.primary, *candidate.planned_continuations)
        return (
            self.status is MessageRootStatus.ACTIVE
            and len(planned) == len(self.messages)
            and all(message.shows(plan) for message, plan in zip(self.messages, planned, strict=True))
        )

    def needs_spread_delivery(self, candidate: _Candidate[RenderTargetT], *, max_messages: int) -> bool:
        """Use spread delivery to manage continuations or repair a previous attempt."""
        return (
            bool(candidate.continuations)
            or len(self.messages) > 1
            or (max_messages > 1 and any(message.needs_repair for message in self.messages))
        )

    def needs_write(self, candidate: _Candidate[RenderTargetT]) -> tuple[bool, ...]:
        """Which messages need a write to show the candidate."""
        planned = (candidate.primary, *candidate.planned_continuations)
        return tuple(
            (index == 0 and self.status is not MessageRootStatus.ACTIVE)
            or index >= len(self.messages)
            or not self.messages[index].shows(plan)
            for index, plan in enumerate(planned)
        )

    def suppress(
        self, candidate: _ApplicationCandidate[RenderTargetT], profile: OperationRecorder = NOOP_OPERATION
    ) -> None:
        """Commit application state while retaining the visible generation and view."""
        errors = self._commit_application(candidate)
        if isinstance(candidate, _Candidate):
            candidate.view.stop()
            for drawn in candidate.continuations:
                drawn.view.stop()
        self._committed()
        self.suppressed += 1
        profile.increment("mount.suppressed", 1)
        logger.debug("mount %s: render identical to the live generation, edit suppressed", self._mount_id)
        if errors is not None:
            raise errors

    def commit_renewal(self, candidate: _LifecycleCandidate) -> None:
        """Publish renewal controls while retaining the hidden application runtime."""
        self._settle(candidate, "commit renewal")
        # Renewal changes controls while the delivery keeps the existing attachments.
        plan = _MessagePlan(candidate.rendered.plan, candidate.handlers, self.assets)
        previous = self.messages[0].view
        if previous is not None:
            previous.stop()
        candidate.view.timeout = self._remaining_timeout()
        self.messages = (_PublishedMessage(plan, candidate.view, candidate.generation), *self.messages[1:])
        self.status = MessageRootStatus.RENEWAL_ARMED
        self._track()
        self._presented()

    def discard(self, candidate: _SettlementCandidate[RenderTargetT]) -> None:
        """Release staged resources without applying proposed presentation updates."""
        self._settle(candidate, "roll back")
        if not isinstance(candidate, _PlannedCandidate) and candidate.view is not self.view:
            candidate.view.stop()
        if isinstance(candidate, _Candidate):
            for index, drawn in enumerate(candidate.continuations, start=1):
                if index >= len(self.messages) or drawn.view is not self.messages[index].view:
                    drawn.view.stop()
        if not isinstance(candidate, _LifecycleCandidate):
            self._runtime.discard(candidate.render)
        self.mark_dirty()

    @contextmanager
    def delivery(self, candidate: _Candidate[RenderTargetT] | _LifecycleCandidate) -> Generator[_DeliveryAttempt]:
        """Record completed and uncertain writes if the transport is interrupted."""
        attempt = _DeliveryAttempt()
        try:
            yield attempt
        except BaseException:
            if isinstance(candidate, _Candidate):
                self._record_interruption(candidate, attempt)
            raise

    def _record_interruption(self, candidate: _Candidate[RenderTargetT], attempt: _DeliveryAttempt) -> None:
        messages = list(self.messages)
        if attempt.trimmed_to is not None:
            for message in messages[attempt.trimmed_to :]:
                if message.view is not None:
                    message.view.stop()
            del messages[attempt.trimmed_to :]
        planned = (candidate.primary, *candidate.planned_continuations)
        views = (candidate.view, *(drawn.view for drawn in candidate.continuations))
        for index, (plan, view) in enumerate(zip(planned, views, strict=True)):
            if index not in attempt.written and index != attempt.writing:
                continue
            messages.extend(_PublishedMessage() for _ in range(index + 1 - len(messages)))
            previous = messages[index]
            if index == attempt.writing:
                if previous.status is not _MessageStatus.UNADOPTED:
                    messages[index] = replace(previous, status=_MessageStatus.UNCERTAIN)
                continue
            if previous.view is not None and previous.view is not view:
                previous.view.stop()
            messages[index] = _PublishedMessage(plan, view, candidate.generation, _MessageStatus.UNADOPTED)
        self.messages = tuple(messages)
        if 0 in attempt.written:
            self.status = MessageRootStatus.ACTIVE
            candidate.view.timeout = self._remaining_timeout()
            self._track()

    def close(self) -> None:
        """End any staged test render, stop the committed view, and release the committed plan."""
        self.supersede()
        self.plans.exact.clear()
        for message in self.messages:
            if message.view is not None:
                message.view.stop()
        self.messages = tuple(replace(message, view=None) for message in self.messages)
