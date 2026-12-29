"""Discord screens with reusable policy and owned child flows."""

from collections.abc import Awaitable, Callable, Hashable
from dataclasses import dataclass, field, replace
from enum import StrEnum
from functools import cached_property, partial
from typing import TYPE_CHECKING, Any, ClassVar, Unpack, cast

import discord
from discord import app_commands
from squid_i18n import Text
from squid_reactivity import state
from squid_reactivity.completion import Completion
from squid_reactivity.transactions import current_transaction
from squid_ui.authoring.semantic import LayoutNode
from squid_ui.errors import FailureCollector
from squid_ui.ext.discord._shutdown import cleanup_outside_action
from squid_ui.ext.discord.access import OutsiderPress
from squid_ui.ext.discord.actions import ActionResponder
from squid_ui.ext.discord.command_tree import CommandTree
from squid_ui.ext.discord.contracts import FacadeContent, Private
from squid_ui.ext.discord.events import ActionEvent
from squid_ui.ext.discord.lifetime import CloseReason
from squid_ui.ext.discord.request import Request, _resolve_request
from squid_ui.ext.discord.response import Abandoned, Presented, Rejected, ResponseOverrides, ResponseSpec, invoker_only
from squid_ui.ext.discord.session_specs import SessionSpec
from squid_ui.ext.discord.target_types import ComponentsV2Target
from squid_ui.interactions import ActionEvent as PortableActionEvent
from squid_ui.routing import Endpoint, RouteRef
from squid_ui.runtime.definition import Component
from squid_ui.runtime.tasks import anyio, task_is_within

if TYPE_CHECKING:
    from squid_ui.ext.discord.facade import Scope
    from squid_ui.ext.discord.messages.root import MessageRoot
    from squid_ui.ext.discord.sessions import Session


type ScreenNode[ClientT: discord.Client = discord.Client] = LayoutNode[ComponentsV2Target, Request[Any, ClientT]]


class ScreenCancelReason(StrEnum):
    TIMEOUT = "timeout"
    PARENT_CLOSED = "parent_closed"
    SCOPE_CLOSED = "scope_closed"
    REPLACED = "replaced"
    CLOSED = "closed"
    USER = "user"
    SHUTDOWN = "shutdown"
    FAILURE = "failure"


@dataclass(frozen=True, slots=True)
class Completed[ResultT]:
    """A screen's accepted result."""

    value: ResultT


@dataclass(frozen=True, slots=True)
class Cancelled:
    """A screen ended without accepting a result."""

    reason: ScreenCancelReason = ScreenCancelReason.CLOSED


@dataclass(frozen=True, slots=True, kw_only=True)
class ScreenResultEvent[ResultT](PortableActionEvent[Request[Any]]):
    """A child result dispatched with fresh authority for the parent screen."""

    value: ResultT


@dataclass
class _Flow[ResultT, OwnerT, ClientT: discord.Client]:
    scope: Scope[OwnerT, ClientT] | None = None
    opening: Request[OwnerT, ClientT] | None = None
    root: MessageRoot | None = None
    parent: Screen[Any, Any, Any] | None = None
    on_result: Callable[[ScreenResultEvent[ResultT]], Awaitable[None]] | None = None
    on_cancel: Callable[[Cancelled], Awaitable[None]] | None = None
    outcome: Completed[ResultT] | Cancelled | None = None
    done: Completion[Completed[ResultT] | Cancelled] = field(default_factory=Completion)
    claimed: bool = False
    opened: bool = False
    closing: bool = False
    closing_task: int | None = None


class Screen[ResultT = None, OwnerT = Any, ClientT: discord.Client = discord.Client](
    Component[ComponentsV2Target, Request[Any, ClientT]]
):
    """A single presentation whose outcome and children end with its owning scope.

    Declare reusable delivery settings in ``policy``. Operational settings omitted there
    inherit installation defaults. Set ``session_key`` on an instance to override the
    session policy's key; an explicit delivery key takes precedence. ``None`` uses the
    policy's key. ``complete`` and ``cancel`` stage intentions in the
    current action; a rollback leaves the screen open. Child callbacks receive fresh
    parent action authority, never the request that originally opened the child.
    """

    event_frontend: ClassVar[str | None] = "discord"
    policy: ClassVar[ResponseSpec] = ResponseSpec(audience="personal", access=invoker_only)
    __response_spec__: ClassVar[ResponseSpec]
    session_key: Hashable | None = state(None)
    opened_from: RouteRef | None = state(None)
    """The address that opened this screen, set by the application's route delivery."""

    def __init_subclass__(cls, **kwargs: object) -> None:
        super().__init_subclass__(**kwargs)
        cls.__response_spec__ = cls._screen_compile_response_spec()

    @classmethod
    def _screen_compile_response_spec(cls) -> ResponseSpec:
        if not isinstance(cls.policy, ResponseSpec):
            msg = "Screen.policy must be a ResponseSpec"
            raise TypeError(msg)
        policy = ResponseSpec(audience="personal", access=invoker_only).overlay(cls.policy)
        if policy.audience not in ("public", "personal") and not isinstance(policy.audience, Private):
            msg = "screen audience must be 'public', 'personal', or Private"
            raise TypeError(msg)
        if (
            policy.access is not None
            and policy.access is not invoker_only
            and not callable(getattr(policy.access, "check", None))
        ):
            msg = "screen access must be an access policy, invoker_only, or None"
            raise TypeError(msg)
        if isinstance(policy.session, SessionSpec) and policy.session.name is None:
            policy = replace(policy, session=replace(policy.session, name=f"{cls.__module__}.{cls.__qualname__}"))
        return policy

    @cached_property
    def _screen_flow(self) -> _Flow[ResultT, OwnerT, ClientT]:
        return _Flow()

    @property
    def owner(self) -> OwnerT:
        scope = self._screen_flow.scope
        if scope is None:
            msg = "screen owner is unavailable before presentation"
            raise RuntimeError(msg)
        return scope.owner

    @property
    def opening(self) -> Request[OwnerT, ClientT] | None:
        """The opening request, or None for out-of-band delivery."""
        return self._screen_flow.opening

    def mention(self, command: app_commands.Command[Any, ..., Any] | str) -> Text:
        """Text that puts `command` in the reader's message box; see `Request.mention`."""
        if self.opening is None:
            return CommandTree.unknown(command if isinstance(command, str) else command.qualified_name)
        return self.opening.mention(command)

    @property
    def parent(self) -> Screen[Any, Any, Any] | None:
        return self._screen_flow.parent

    @property
    def session(self) -> Session | None:
        """The live session, including during the first load and render."""
        state = self._screen_flow
        if state.scope is None or state.root is None:
            return None
        return state.scope.runtime.sessions.session_for(state.root)

    @property
    def outcome(self) -> Completed[ResultT] | Cancelled | None:
        return self._screen_flow.outcome

    @property
    def close_reason(self) -> CloseReason | None:
        """The owning message's closure cause, available during the final render.

        The screen's outcome separately records its result or cancellation.
        """
        root = self._screen_flow.root
        return None if root is None else root.close_reason

    @property
    def expired(self) -> bool:
        """Whether this screen timed out or the bot stopped, including during its final render."""
        reason = self.close_reason
        return reason is not None and reason.expired

    def resume_at(self) -> RouteRef | None:
        """Where the Continue button on this screen goes once it has expired.

        By default, the address the screen was opened from, if any. Override it to follow the
        reader to another tab or item, or return None to leave the button out, such as when the
        screen has finished its work or offers its own way back.
        """
        return self.opened_from

    async def wait(self) -> Completed[ResultT] | Cancelled:
        """Observe closure without cancelling it when this waiter is cancelled."""
        if current_transaction() is not None:
            msg = "wait for a screen outside the action transaction"
            raise RuntimeError(msg)
        state = self._screen_flow
        if state.root is not None:
            state.root._check_shutdown_wait()
        if state.closing_task is not None and task_is_within({state.closing_task}):
            message = "screen closure cannot wait for its own completion"
            raise RuntimeError(message)
        return await state.done.wait()

    async def on_close(self, outcome: Completed[ResultT] | Cancelled) -> None:
        """Run once after owned children close; failures join supervised shutdown."""

    async def answer_outsider(
        self, request: Request[Any, ClientT], press: OutsiderPress
    ) -> FacadeContent[ClientT] | None:
        """Choose what to send someone who pressed this screen without access to it.

        Typically a fresh screen of their own, at the place the press would have taken them.
        `request` is theirs, so whatever it loads uses their permissions; the answer is sent
        only to them and this screen is left unchanged. Return None to refuse them as usual.
        Only presses and selections reach here, never modal submissions or child results.
        """
        return None

    async def _screen_answer_outsider(self, interaction: discord.Interaction, press: OutsiderPress) -> bool:
        root = self._screen_require_root()
        request = await _resolve_request(interaction, root=root)
        answer = await self.answer_outsider(request, press)
        if answer is None:
            return False
        await request.respond(answer, audience="personal")
        return True

    def _screen_claim(self, scope: Scope[OwnerT, ClientT], opening: Request[OwnerT, ClientT] | None) -> None:
        state = self._screen_flow
        if state.claimed or state.closing:
            msg = "this Screen instance has already been presented; use one presentation attempt per instance"
            raise RuntimeError(msg)
        if state.parent is not None:
            parent = state.parent._screen_flow
            if parent.scope is not scope or parent.closing or parent.root is None or parent.root.finished:
                msg = "the parent screen is no longer available in this scope"
                raise RuntimeError(msg)
        state.claimed = True
        state.scope = scope
        state.opening = opening

    def _screen_bind(self, root: MessageRoot) -> None:
        state = self._screen_flow
        if not state.claimed or state.closing or state.root is not None:
            msg = "screen cannot bind another root or bind after closure"
            raise RuntimeError(msg)
        state.root = root
        root.on_finish(self._screen_root_finished)
        root.resume_at = self.resume_at
        if type(self).answer_outsider is not Screen.answer_outsider:
            root.answer_outsider = self._screen_answer_outsider
        if state.parent is not None:
            parent_root = state.parent._screen_require_root()
            parent_root._lifetime.adopt(root._lifetime)

    def _screen_opened(self) -> None:
        state = self._screen_flow
        parent = state.parent
        if state.closing or (
            parent is not None and (parent._screen_flow.closing or parent._screen_require_root().finished)
        ):
            msg = "the screen closed during presentation"
            raise RuntimeError(msg)
        state.opened = True

    async def _screen_opening_failed(self) -> None:
        state = self._screen_flow
        if state.root is not None or state.done.done:
            return
        scope = state.scope
        host = None if scope is None else scope.runtime.execution_host
        await cleanup_outside_action(partial(self._screen_close, ScreenCancelReason.CLOSED), host)

    def _screen_require_root(self) -> MessageRoot:
        root = self._screen_flow.root
        if root is None:
            msg = "screen is not bound to a message"
            raise RuntimeError(msg)
        return root

    def _screen_validate_event(self, event: ActionEvent[ClientT]) -> ActionResponder:
        state = self._screen_flow
        root = self._screen_require_root()
        responder = event.responder
        if (
            state.closing
            or root.finished
            or not isinstance(responder, ActionResponder)
            or responder.message_root is not root
            or not responder._action_active
            or event.context.root is not root
            or event.context.scope is not state.scope
        ):
            msg = "screen operations require its current action event"
            raise RuntimeError(msg)
        return responder

    def complete(self, event: ActionEvent[ClientT], value: ResultT) -> None:
        """Stage a result; publish it only after the action and parent callback succeed."""
        self._screen_stage_outcome(event, Completed(value))

    def cancel(self, event: ActionEvent[ClientT]) -> None:
        """Stage user cancellation after this action commits."""
        self._screen_stage_outcome(event, Cancelled(ScreenCancelReason.USER))

    def _screen_stage_outcome(self, event: ActionEvent[ClientT], outcome: Completed[ResultT] | Cancelled) -> None:
        responder = self._screen_validate_event(event)
        state = self._screen_flow
        root = self._screen_require_root()
        if root.resolving or state.outcome is not None:
            msg = "a screen result is already pending or accepted"
            raise RuntimeError(msg)
        root.resolving = True

        def rolled_back(*_args: object) -> None:
            root.resolving = False

        async def accept() -> None:
            try:
                if state.closing or root.finished:
                    return
                parent = state.parent
                if isinstance(outcome, Completed) and parent is not None:
                    callback = state.on_result
                    assert callback is not None

                    completed_value = outcome.value

                    async def deliver(fresh: PortableActionEvent[Request[Any]]) -> None:
                        await callback(fresh.recast(ScreenResultEvent[ResultT], value=completed_value))

                        def committed(*_args: object) -> None:
                            # A parent may itself complete in this callback. Publish the
                            # child result at commit before that parent's cleanup begins.
                            if not state.closing:
                                state.outcome = outcome

                        fresh.transaction.after_commit(committed)

                    parent_root = parent._screen_require_root()
                    try:
                        accepted = await parent_root._dispatch_screen_result(responder.interaction, deliver)
                    except BaseException:
                        # Rendering can fail after the parent accepted the result. Its
                        # committed outcome still closes the child and cannot be retried.
                        if state.outcome is outcome:
                            await root.finish()
                        raise
                    if not accepted:
                        if parent_root.finished or parent._screen_flow.closing:
                            await self._screen_close(ScreenCancelReason.PARENT_CLOSED)
                        return
                state.outcome = outcome
                if parent is not None and root.ephemeral:
                    # The parent now holds the result. Delete the private child message rather
                    # than leave it behind with disabled controls; nobody else can see it.
                    await root.dismiss()
                else:
                    await root.finish()
            finally:
                root.resolving = False

        try:
            event.transaction.after_rollback(rolled_back)
            responder.on_success(accept, name=f"{type(self).__qualname__}.resolve")
        except BaseException:
            root.resolving = False
            raise

    async def open_child[ChildResultT](
        self,
        event: ActionEvent[ClientT],
        child: Screen[ChildResultT, Any, ClientT],
        *,
        on_result: Callable[[ScreenResultEvent[ChildResultT]], Awaitable[None]],
        on_cancel: Callable[[Cancelled], Awaitable[None]] | None = None,
        **overrides: Unpack[ResponseOverrides],
    ) -> Presented[Screen[ChildResultT, Any, ClientT]] | Rejected | Abandoned:
        """Open a child with its own admission policy and attach its lifetime to this screen."""
        self._screen_validate_event(event)
        return await self.present_child(event.context, child, on_result=on_result, on_cancel=on_cancel, **overrides)

    async def present_child[ChildResultT, RequestOwnerT](
        self,
        request: Request[RequestOwnerT, ClientT],
        child: Screen[ChildResultT, OwnerT, ClientT],
        *,
        on_result: Callable[[ScreenResultEvent[ChildResultT]], Awaitable[None]],
        on_cancel: Callable[[Cancelled], Awaitable[None]] | None = None,
        **overrides: Unpack[ResponseOverrides],
    ) -> Presented[Screen[ChildResultT, OwnerT, ClientT]] | Rejected | Abandoned:
        """Present a child from an authorized request, including a separate command interaction.

        The request supplies delivery authority. The parent owns the child and handles its result
        under the parent's own access policy and action lock.
        """
        state, child_state = self._screen_flow, child._screen_flow
        if child is self or child_state.parent is not None or child_state.claimed or child_state.closing:
            msg = "a child screen must be a fresh unattached instance"
            raise RuntimeError(msg)
        scope = state.scope
        if (
            scope is None
            or scope.runtime is not request.runtime
            or state.closing
            or self._screen_require_root().finished
        ):
            msg = "the parent screen is no longer available in this runtime"
            raise RuntimeError(msg)
        host = scope.runtime.execution_host
        if host is None:
            msg = "screen flows require an execution host"
            raise RuntimeError(msg)
        child_state.parent = self
        child_state.on_result = on_result
        child_state.on_cancel = on_cancel

        async def rollback_child() -> None:
            await child._screen_close(ScreenCancelReason.CLOSED)

        if request._transaction is not None:
            request._transaction.after_rollback(lambda *_args: host.start_cleanup(rollback_child))
        result = await request._respond_in_scope(scope, child, **overrides)
        if isinstance(result, Presented):
            return cast(Presented[Screen[ChildResultT, OwnerT, ClientT]], result)
        assert isinstance(result, Rejected | Abandoned)
        return result

    async def act(
        self, request: Request[Any, ClientT], action: Callable[[PortableActionEvent[Request[Any]]], Awaitable[None]]
    ) -> bool:
        """Run `action` on this screen for another interaction, such as a slash command.

        The action runs like a press on this screen: under its access policy and action lock,
        in one transaction, then the screen redraws through its own message. Replies such as
        `event.notice` go to the request's interaction. Returns False if the screen closed
        first or the action did not commit.
        """
        interaction = request.interaction
        if interaction is None:
            msg = "acting on a screen requires an interaction"
            raise RuntimeError(msg)
        root = self._screen_flow.root
        if root is None or root.finished or self._screen_flow.closing:
            return False
        return await root._dispatch_screen_result(interaction, action)

    async def _screen_close(self, reason: ScreenCancelReason) -> None:
        state = self._screen_flow
        root = state.root
        if state.outcome is None:
            state.outcome = Cancelled(reason)
        if root is not None:
            await root.finish(reason=CloseReason.CLOSED if reason is ScreenCancelReason.USER else CloseReason(reason))
        else:
            await self._screen_finalize()

    async def _screen_root_finished(self, root: MessageRoot) -> None:
        state = self._screen_flow
        if state.outcome is None:
            reason = root.close_reason or CloseReason.CLOSED
            state.outcome = Cancelled(ScreenCancelReason(reason))
        await self._screen_finalize()

    async def _screen_finalize(self) -> None:
        state = self._screen_flow
        if state.closing:
            return
        state.closing = True
        state.closing_task = anyio.get_current_task().id
        outcome = state.outcome
        assert outcome is not None
        failures = FailureCollector("screen closure failed")
        try:
            if state.opened and isinstance(outcome, Cancelled) and state.on_cancel is not None:
                with failures:
                    await state.on_cancel(outcome)
            with failures:
                await self.on_close(outcome)
        finally:
            state.on_result = None
            state.on_cancel = None
            state.done.resolve(outcome)
            state.closing_task = None
        failures.raise_group()


Screen.__response_spec__ = Screen._screen_compile_response_spec()


def endpoint_response_spec(endpoint: Endpoint[Any, ResponseSpec, ...]) -> ResponseSpec:
    """The spec a route answers with: its own `meta` over its owning screen's spec.

    Free-function routes have no owner and start from a personal audience.
    """
    owner = endpoint.owner
    base = (
        owner.__response_spec__
        if owner is not None and issubclass(owner, Screen)
        else ResponseSpec(audience="personal")
    )
    return base.overlay(endpoint.meta)


__all__ = ["Cancelled", "Completed", "Screen", "ScreenCancelReason", "ScreenResultEvent", "endpoint_response_spec"]
