"""Own a message root's Discord messages and the candidates it publishes to them.

A root shows one message, or several when it spreads a long document over continuations.
Each `_Message` keeps, for one position, the authority to write that message and the
plan, view, and generation it last confirmed. Position 0 is the first message.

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
from typing import cast

import discord
from squid_ui.content.assets import Asset
from squid_ui.errors import LayoutInvariantError
from squid_ui.ext.discord import delivery as deliver
from squid_ui.ext.discord import scene
from squid_ui.ext.discord.delivery import DeleteHandle, DeliveryResult, EditHandle, StaleHandleError, _is_stale
from squid_ui.ext.discord.messages.candidates import (
    _Candidate,
    _MessagePlan,
    _PlanEnvironment,
    _PlannedRender,
)
from squid_ui.ext.discord.messages.contracts import MessageRootStatus
from squid_ui.ext.discord.messages.payload import MessagePayload
from squid_ui.ext.discord.messages.reconciliation import _DeliveryReport, _MessageReconciliation
from squid_ui.ext.discord.messages.wiring import AnyMountedView
from squid_ui.ext.discord.target_types import DiscordTarget
from squid_ui.interactions import ActionBinding, ActionMode
from squid_ui.interactions.forms import FormBinding
from squid_ui.paths import ROOT, Path
from squid_ui.planning.caches import ExactPlanCache
from squid_ui.planning.result import PlanResult
from squid_ui.profiling import NOOP_OPERATION, GenerationDecision, OperationRecorder
from squid_ui.runtime.owner import ComponentRuntime, RenderCandidate

logger = logging.getLogger(__name__)


class _MessageStatus(Enum):
    CURRENT = auto()
    MISSED = auto()
    UNCERTAIN = auto()
    UNADOPTED = auto()
    RETIRING = auto()


class _ControlDisposition(Enum):
    RUN = auto()
    STALE = auto()
    REFRESH = auto()


@dataclass(slots=True, eq=False)
class _Message:
    """One of a root's Discord messages: the authority to write it and what it shows.

    `sent` says whether Discord has the message. A planned position whose send failed
    keeps its place, marked MISSED, until a later delivery sends it.

    Interaction handles are attempted before standing authority. Renewal keeps permanent
    authority and otherwise adopts both edit and delete capabilities of a fresh token.
    """

    message_id: int | None = None
    handle: EditHandle | None = None
    delete_handle: DeleteHandle | None = None
    sent: bool = False
    confirmed: _MessagePlan | None = None
    view: AnyMountedView | None = None
    generation: int = 0
    status: _MessageStatus = _MessageStatus.CURRENT

    @property
    def retiring(self) -> bool:
        return self.status is _MessageStatus.RETIRING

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

    def show(self, planned: _MessagePlan, view: AnyMountedView, generation: int, status: _MessageStatus) -> None:
        """Record a display, stopping the view it replaces."""
        if self.view is not None and self.view is not view:
            view.succeed(self.view)
        self.confirmed, self.view, self.generation, self.status = planned, view, generation, status

    def take(self, result: DeliveryResult) -> None:
        """Adopt the message and authority a destination created."""
        self.message_id, self.handle, self.delete_handle = result.message_id, result.handle, result.delete_handle
        self.sent = True

    def renew(self, handle: EditHandle) -> None:
        if self.handle is not None and self.handle.permanent:
            return
        self.adopt(handle)

    def adopt(self, handle: EditHandle) -> bool:
        """Accept replacement authority unless it would downgrade a permanent handle."""
        if self.handle is not None and self.handle.permanent and not handle.permanent:
            return False
        self.handle = handle
        if hasattr(handle, "delete"):
            self.delete_handle = cast(DeleteHandle, handle)
        return True

    async def write(
        self,
        payload: MessagePayload,
        *,
        keep_attachments: bool,
        through: EditHandle | None,
        profile: OperationRecorder = NOOP_OPERATION,
    ) -> EditHandle | None:
        """Try interaction then standing authority, forgetting a stale standing handle.

        Returns the handle that wrote, or None when neither could.
        """
        candidates = (through,) if through is self.handle else (through, self.handle)
        for handle in candidates:
            if handle is None or handle.expired():
                continue
            try:
                source = "interaction" if handle is through else "standing"
                handle_type = f"{type(handle).__module__}.{type(handle).__qualname__}"
                with profile.span("discord_write", attributes={"source": source, "handle": handle_type}):
                    await handle.write(payload, keep_attachments=keep_attachments)
            except StaleHandleError:
                logger.debug("discarded a stale edit handle for message %s", self.message_id, exc_info=True)
                if handle is self.handle:
                    self.handle = None
                continue
            return handle
        return None

    async def delete(self, mount_id: str) -> None:
        """Delete the message from Discord, or log it if it is already gone or we cannot delete it."""
        if not self.sent:
            return
        if self.delete_handle is None:
            self.sent = False
            logger.warning("mount %s cannot delete a message it no longer needs", mount_id)
            return
        self.status = _MessageStatus.RETIRING
        try:
            await self.delete_handle.delete()
        except StaleHandleError, discord.NotFound:
            logger.debug("mount %s could not delete a message it no longer needs", mount_id, exc_info=True)
        self.sent = False

    def close(self) -> None:
        if self.view is not None:
            self.view.stop()


@dataclass(frozen=True, slots=True)
class _AdoptedPlan:
    """The application plan whose bindings and presentation updates are in force."""

    planned: _PlannedRender
    environment: _PlanEnvironment


class _MessagePublication[RenderTargetT: DiscordTarget]:
    """Track the adopted plan and each of the root's messages.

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
        self.plan_cache: ExactPlanCache = ExactPlanCache()
        self.status = MessageRootStatus.ACTIVE
        self._adopted: _AdoptedPlan | None = None
        self.messages: list[_Message] = [_Message()]
        self.follow_up: deliver.MessageDestination | None = None
        """Sends another message beside the first, when the first delivery offered a way."""
        self.issued = 0
        self.pending: _Candidate[RenderTargetT] | None = None
        self.dirty = False
        self.suppressed = 0
        self._behind = False
        self._missed_by: RenderCandidate[RenderTargetT] | None = None
        """The render already staged when the last action committed, which lacks its changes."""

    @property
    def first(self) -> _Message:
        return self.messages[0]

    @property
    def view(self) -> AnyMountedView | None:
        return self.messages[0].view

    @property
    def generation(self) -> int:
        return self.messages[0].generation

    @property
    def continuations(self) -> list[_Message]:
        return self.messages[1:]

    @property
    def stale(self) -> frozenset[int]:
        return frozenset(index for index, message in enumerate(self.messages) if message.needs_repair)

    @property
    def plan(self) -> PlanResult | None:
        if self.status is MessageRootStatus.RENEWAL_ARMED:
            confirmed = self.messages[0].confirmed
            return None if confirmed is None else confirmed.plan
        return None if self._adopted is None else self._adopted.planned.plan

    @property
    def handlers(self) -> Mapping[str, ActionBinding]:
        if self.status is MessageRootStatus.RENEWAL_ARMED:
            confirmed = self.messages[0].confirmed
            return {} if confirmed is None else confirmed.bindings
        return {} if self._adopted is None else self._adopted.planned.handlers

    def control(self, key: str) -> scene.Button | scene.Select | scene.EntitySelect | None:
        if self._adopted is not None and self.status is not MessageRootStatus.RENEWAL_ARMED:
            for message in self._adopted.planned.messages:
                if key in message.controls:
                    return message.controls[key]
        return None

    @property
    def form_bindings(self) -> Mapping[str, FormBinding]:
        if self._adopted is None or self.status is MessageRootStatus.RENEWAL_ARMED:
            return {}
        return self._adopted.planned.form_bindings

    def form_plan(self, key: str) -> object | None:
        """The modal prepared with the message that shows this form's trigger."""
        if key not in self.form_bindings or self._adopted is None:
            return None
        return next(
            (plan for message in self._adopted.planned.messages if (plan := message.plan.form_plans.get(key))), None
        )

    @property
    def assets(self) -> tuple[Asset, ...]:
        confirmed = self.messages[0].confirmed
        return () if confirmed is None else confirmed.assets

    @property
    def anchors(self) -> tuple[Path | None, ...]:
        return () if self._adopted is None else self._adopted.planned.anchors

    def index_of(self, message_id: int | None) -> int:
        """Which message has this id; 0 for the first message and for any unknown id."""
        if message_id is not None:
            for index, message in enumerate(self.messages[1:], start=1):
                if message.message_id == message_id:
                    return index
        return 0

    def reuse_adopted(self, render: RenderCandidate[RenderTargetT]) -> _PlannedRender[RenderTargetT] | None:
        """Reuse the adopted layout while the render and every message agree."""
        adopted = self._adopted
        if (
            adopted is None
            or adopted.planned.render is None
            or render.tree is not adopted.planned.render.tree
            or self.status is not MessageRootStatus.ACTIVE
            or adopted.environment != self._environment()
            or any(message.needs_repair for message in self.messages)
        ):
            return None
        return replace(adopted.planned, render=render, session_updates=())

    def repaint_plan(self) -> PlanResult | None:
        """Return the confirmed application scene that can keep its existing control IDs."""
        first = self.messages[0]
        if self.status is MessageRootStatus.RENEWAL_ARMED or first.confirmed is None or first.needs_repair:
            return None
        return first.confirmed.plan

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
            if message.retiring or (generation == message.generation and message.status is _MessageStatus.UNADOPTED):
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

        Forms and screen results use the first message's generation. Their interaction can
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
        """Check that the first message still shows this renewal control."""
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
        self._missed_by = self._runtime.staged

    def stage_only(self, candidate: _Candidate[RenderTargetT]) -> None:
        """Retain a synchronous test render until it is committed or superseded."""
        self.pending = candidate

    def supersede(self) -> None:
        if self.pending is not None:
            self.discard(self.pending)

    @contextmanager
    def attempt(self, candidate: _Candidate[RenderTargetT]) -> Generator[None]:
        """Discard an unsettled candidate on every exit, including cancellation."""
        try:
            yield
        finally:
            if not candidate.settled:
                self.discard(candidate)

    def _settle(self, candidate: _Candidate[RenderTargetT], ending: str) -> None:
        if candidate.settled:
            generation = "undrawn" if candidate.drawn is None else candidate.generation
            message = f"mount {self._mount_id}: candidate generation {generation} already settled, cannot {ending}"
            raise LayoutInvariantError(message)
        candidate.settled = True
        if self.pending is candidate:
            self.pending = None

    def _commit_application(self, candidate: _Candidate[RenderTargetT]) -> ExceptionGroup[Exception] | None:
        self._settle(candidate, "commit")
        planned = candidate.planned
        assert planned.render is not None
        presentation = self._runtime.presentation
        presentation.apply_updates(planned.session_updates)
        self.plan_cache.commit(planned.plan, presentation)
        plans = tuple(message.plan for message in planned.messages)
        visible = (
            None
            if any(plan.visible_components is None for plan in plans)
            else {ROOT}.union(*(plan.visible_components or frozenset() for plan in plans))
        )
        errors = self._runtime.commit(planned.render, visible=visible, document=planned.plan.query_document)
        self._adopted = _AdoptedPlan(replace(planned, session_updates=()), self._environment())
        self.dirty = self._runtime.dirty
        self._behind = self._behind and self.dirty and self._missed_by is planned.render
        self._missed_by = None
        return errors

    def commit(self, candidate: _Candidate[RenderTargetT], delivery: _DeliveryReport) -> None:
        """Publish a delivered candidate: an application render, or the renewal screen."""
        if not delivery.committable:
            message = "an abandoned delivery cannot be published"
            raise LayoutInvariantError(message)
        if candidate.renewal:
            self._commit_renewal(candidate)
        else:
            self._commit_presented(candidate, delivery)

    def _commit_presented(self, candidate: _Candidate[RenderTargetT], delivery: _DeliveryReport) -> None:
        """Adopt the plan and retain confirmed displays for messages it missed."""
        assert candidate.drawn is not None
        errors = self._commit_application(candidate)
        for index, drawn in enumerate(candidate.drawn):
            message = self._at(index)
            if index in delivery.written:
                message.show(drawn.planned, drawn.view, candidate.generation, _MessageStatus.CURRENT)
                continue
            drawn.view.stop()
            # A missed retry cannot resolve the display left by an interrupted write.
            if not (index in delivery.missed and message.needs_repair):
                message.status = _MessageStatus.MISSED if index in delivery.missed else _MessageStatus.CURRENT
        for dropped in self.messages[len(candidate.drawn) :]:
            dropped.close()
        del self.messages[len(candidate.drawn) :]
        if 0 in delivery.written:
            self._activate(candidate)
        if delivery.missed:
            self.dirty = True
        self._committed()
        self._presented()
        if errors is not None:
            raise errors

    def _activate(self, candidate: _Candidate[RenderTargetT]) -> None:
        """Make the first message's newly written view the one that times the root out."""
        assert candidate.drawn is not None
        self.status = MessageRootStatus.ACTIVE
        candidate.drawn[0].view.timeout = self._remaining_timeout()
        self._track()

    def same_as_live(self, planned: _PlannedRender[RenderTargetT]) -> bool:
        """Whether the plan can use the existing views and control IDs."""
        return (
            self.status is MessageRootStatus.ACTIVE
            and len(planned.messages) == len(self.messages)
            and all(message.shows(plan) for message, plan in zip(self.messages, planned.messages, strict=True))
        )

    def needs_spread_delivery(self, candidate: _Candidate[RenderTargetT], *, max_messages: int) -> bool:
        """Use spread delivery to manage continuations or repair a previous attempt.

        The renewal screen replaces only the first message and never spreads.
        """
        return not candidate.renewal and (
            len(candidate.planned.messages) > 1
            or len(self.messages) > 1
            or (max_messages > 1 and any(message.needs_repair for message in self.messages))
        )

    def needs_write(self, candidate: _Candidate[RenderTargetT]) -> tuple[bool, ...]:
        """Which messages need a write to show the candidate."""
        return tuple(
            (index == 0 and self.status is not MessageRootStatus.ACTIVE)
            or index >= len(self.messages)
            or not self.messages[index].shows(plan)
            for index, plan in enumerate(candidate.planned.messages)
        )

    def suppress(self, candidate: _Candidate[RenderTargetT], profile: OperationRecorder = NOOP_OPERATION) -> None:
        """Commit application state while retaining the visible generation and view."""
        errors = self._commit_application(candidate)
        for view in candidate.views:
            view.stop()
        self._committed()
        self.suppressed += 1
        profile.increment("mount.suppressed", 1)
        logger.debug("mount %s: render identical to the live generation, edit suppressed", self._mount_id)
        if errors is not None:
            raise errors

    def _commit_renewal(self, candidate: _Candidate[RenderTargetT]) -> None:
        """Publish renewal controls while retaining the hidden application runtime."""
        self._settle(candidate, "commit renewal")
        assert candidate.drawn is not None
        drawn = candidate.drawn[0]
        # Renewal changes controls while the delivery keeps the existing attachments.
        planned = replace(drawn.planned, assets=self.assets)
        self.messages[0].show(planned, drawn.view, candidate.generation, _MessageStatus.CURRENT)
        drawn.view.timeout = self._remaining_timeout()
        self.status = MessageRootStatus.RENEWAL_ARMED
        self._track()
        self._presented()

    def discard(self, candidate: _Candidate[RenderTargetT]) -> None:
        """Release staged resources without applying proposed presentation updates."""
        self._settle(candidate, "roll back")
        for index, view in enumerate(candidate.views):
            if index >= len(self.messages) or view is not self.messages[index].view:
                view.stop()
        self.mark_dirty()
        if candidate.planned.render is not None:
            self._runtime.discard(candidate.planned.render)

    @contextmanager
    def delivery(
        self, candidate: _Candidate[RenderTargetT], profile: OperationRecorder
    ) -> Generator[_MessageReconciliation[RenderTargetT]]:
        """Record completed and uncertain writes if the transport is interrupted."""
        attempt = _MessageReconciliation(self, candidate, profile)
        try:
            yield attempt
        except BaseException:
            if not candidate.renewal:
                self._record_interruption(candidate, attempt)
            raise

    def _record_interruption(
        self, candidate: _Candidate[RenderTargetT], attempt: _MessageReconciliation[RenderTargetT]
    ) -> None:
        assert candidate.drawn is not None
        for index, drawn in enumerate(candidate.drawn):
            if index not in attempt.written and index != attempt.writing:
                continue
            message = self._at(index)
            if index == attempt.writing:
                if message.status is not _MessageStatus.UNADOPTED:
                    message.status = _MessageStatus.UNCERTAIN
                continue
            message.show(drawn.planned, drawn.view, candidate.generation, _MessageStatus.UNADOPTED)
        if 0 in attempt.written:
            self._activate(candidate)

    def _at(self, index: int) -> _Message:
        """The message at `index`, keeping unsent places for any positions before it."""
        while len(self.messages) <= index:
            self.messages.append(_Message())
        return self.messages[index]

    async def create(self, index: int, payload: MessagePayload, destination: deliver.MessageDestination | None) -> bool:
        """Send the message at `index`, returning False when nothing can send it right now."""
        if destination is None:
            return False
        try:
            result = await destination(payload)
        except StaleHandleError:
            return False
        except discord.HTTPException as error:
            if not _is_stale(error):
                raise
            return False
        self._at(index).take(result)
        return True

    def release(self, message_id: int) -> None:
        """Forget a message another root now shows, so closing this one leaves it alone."""
        for index, message in enumerate(self.messages):
            if message.message_id == message_id:
                message.close()
                self.messages[index] = _Message()

    async def trim(self, count: int) -> None:
        """Delete the messages after the first `count`, forgetting any that cannot be deleted.

        `trim(0)` deletes the first message too but keeps its place, so the root still
        reports the generation it last showed.
        """
        # Finish an interrupted deletion even if a newer render needs its position again.
        while len(self.messages) > 1 and (len(self.messages) > count or self.messages[-1].retiring):
            message = self.messages[-1]
            await message.delete(self._mount_id)
            message.close()
            self.messages.pop()
        if count == 0:
            await self.messages[0].delete(self._mount_id)

    def close(self) -> None:
        """End any staged test render, stop the committed views, and release the committed plan."""
        try:
            self.supersede()
        finally:
            self.plan_cache.clear()
            for message in self.messages:
                message.close()
                message.view = None
