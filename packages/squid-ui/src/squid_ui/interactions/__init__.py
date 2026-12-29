"""Connect planned controls to application handlers without exposing transport details.

Planning keeps Python callbacks in ActionBinding objects, separate from the serializable
Scene. When a control is used, the frontend resolves its binding and supplies an
ActionEvent describing the actor and input. The event's responder handles notices,
forms, and other replies through that frontend.
"""

from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable, Hashable, Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from typing import TYPE_CHECKING, Any, Protocol, Self, overload

from squid_reactivity.transactions import Transaction, TransactionContext
from squid_ui.content.entity import EntityRef
from squid_ui.content.text import TextLike
from squid_ui.context_keys import ExtensionPoint
from squid_ui.paths import Path
from squid_ui.scene.model import ActionMode as ActionMode

if TYPE_CHECKING:
    from squid_ui.interactions.forms import FormIssue, FormLike, SubmitHandler
    from squid_ui.interactions.guards import Guard
    from squid_ui.interactions.scope import InteractionScope, Invocation
    from squid_ui.paths import Key
    from squid_ui.refs import Ref
    from squid_ui.runtime.continuations import PostCommitOperation
    from squid_ui.runtime.histories import HistoryRecorder


@dataclass(frozen=True, slots=True)
class BusySpec:
    """Ask the framework to show that a slow action is running.

    The interim paint is a patch of the scene already on screen — the pressed control
    relabelled, every interactive control disabled — rather than a re-render, because the
    handler is mid-transaction and a re-render would observe half-written state. It appears
    only once the action outlives the mount's `pending_after` threshold, so fast handlers
    never flicker.
    """

    pending: TextLike | None = None
    """What the pressed control says while the handler runs; `None` uses chrome."""
    restore_on_error: bool = True
    """Put the previous scene back before the error hook runs."""


class InteractionKind(StrEnum):
    """The portable interaction shape being dispatched."""

    PRESS = "press"
    SELECTION = "selection"
    SUBMIT = "submit"


class Visibility(StrEnum):
    PUBLIC = "public"
    PRIVATE = "private"


@dataclass(frozen=True, slots=True)
class Actor:
    """Portable identity facts supplied by a frontend."""

    id: str
    display_name: str | None = None


class ActionResponder(Protocol):
    """Frontend response operations available while an action handler is active.

    Portable methods delegate transport details to the frontend. on_success transfers
    work to the execution host after commit; native frontend features remain on the
    event's typed invocation context.
    """

    async def acknowledge(self) -> None: ...

    async def notice(self, text: TextLike, *, visibility: Visibility = Visibility.PRIVATE) -> None: ...

    async def redirect(self, url: str) -> None: ...

    def finish_on_success(self) -> None: ...

    def on_success[ValueT](
        self, callback: Callable[[], Awaitable[ValueT]], *, name: str | None = None
    ) -> PostCommitOperation[ValueT]: ...

    async def present_form(
        self,
        form: FormLike[Any],
        *,
        key: str = "form",
        on_submit: SubmitHandler[Any] | None = None,
        mode: ActionMode | None = None,
        label: TextLike = "",
        record: HistoryRecorder | None = None,
    ) -> None: ...

    def invalidate(self) -> None: ...


class ActionEventView[ContextT = object](ActionResponder, Protocol):
    """Read an event and respond to it across frontend context types."""

    @property
    def context(self) -> ContextT: ...

    @property
    def actor(self) -> Actor: ...

    @property
    def responder(self) -> ActionResponder: ...

    @property
    def locale(self) -> str | None: ...

    @property
    def metadata(self) -> Mapping[str, Any]: ...

    @property
    def transaction(self) -> Transaction: ...

    @overload
    def use[T](self, source: ExtensionPoint[T]) -> tuple[T, ...]: ...

    @overload
    def use[T](self, source: Callable[[], T]) -> T: ...

    def reveal(self, ref: Ref, *keys: Key) -> None: ...


@dataclass(frozen=True, slots=True)
class ActionEvent[ContextT = object]:
    """Portable action input whose response authority ends when the handler returns.

    `context` is the frontend's invocation context. Portable handlers leave its type
    as `object`; frontend handlers specify the capabilities they require. `metadata`
    contains dispatch facts, including the frontend identity.
    """

    actor: Actor
    responder: ActionResponder
    locale: str | None = None
    metadata: Mapping[str, Any] = field(default_factory=dict)
    context: ContextT = field(kw_only=True)
    _transaction: Transaction | None = field(default=None, kw_only=True, repr=False)
    _invocation: Invocation | None = field(default=None, kw_only=True, repr=False, compare=False)

    @property
    def _scope(self) -> InteractionScope:
        if self._invocation is None or self._invocation.scope is None:
            message = "this event requires an active presentation interaction"
            raise RuntimeError(message)
        return self._invocation.scope

    @property
    def transaction(self) -> Transaction:
        """The handler's transaction, supplied by the dispatcher when it starts the handler."""
        if self._transaction is None:
            message = "this event has no handler transaction"
            raise RuntimeError(message)
        return self._transaction

    def recast[EventT: ActionEvent[Any]](
        self, event_type: Callable[..., EventT], /, *values: object, **fields: object
    ) -> EventT:
        """Describe the same interaction as another event type, such as a press as a ChoiceEvent.

        Keep the same interaction scope, transaction and frontend data. Supply the
        new type's own fields through ``values`` and ``fields``.
        """
        return event_type(
            self.actor,
            self.responder,
            self.locale,
            self.metadata,
            *values,
            context=self.context,
            _transaction=self._transaction,
            _invocation=self._invocation,
            **fields,
        )

    @overload
    def use[T](self, source: ExtensionPoint[T]) -> tuple[T, ...]: ...

    @overload
    def use[T](self, source: Callable[[], T]) -> T: ...

    def use[T](self, source: Callable[[], T] | ExtensionPoint[T]) -> T | tuple[T, ...]:
        """Read a plugin or contributions from this control's placement during the handler."""
        return self._scope.use(source)

    def reveal(self, ref: Ref, *keys: Key) -> None:
        """Reveal content after this action commits, consuming the request after delivery.

        Keys find an element inside the one with the ref, as `Ref` describes. Refs resolve in this placement, then its ancestors. Repeating a command
        creates a new intent, including when the target is unchanged. Only runtime-owned
        pagination moves; application-owned pagination must handle its own navigation.
        """
        self._scope.reveal((ref, *keys), self.transaction)
        self.invalidate()

    async def acknowledge(self) -> None:
        await self.responder.acknowledge()

    async def notice(self, text: TextLike, *, visibility: Visibility = Visibility.PRIVATE) -> None:
        await self.responder.notice(text, visibility=visibility)

    async def redirect(self, url: str) -> None:
        await self.responder.redirect(url)

    def finish_on_success(self) -> None:
        """Close this panel if the action succeeds, without waiting for cleanup.

        The handler must finish successfully and its state changes must be accepted
        before closure starts. Failure or cancellation discards the request.
        """
        self.responder.finish_on_success()

    def on_success[ValueT](
        self, callback: Callable[[], Awaitable[ValueT]], *, name: str | None = None
    ) -> PostCommitOperation[ValueT]:
        """Schedule an async operation if this action succeeds.

        Pass a callable, such as ``event.on_success(other_session.finish)``. The
        handler must finish successfully and its state changes must be accepted
        before the host starts the callback. The host owns it through completion,
        even if the interaction stops waiting. The returned handle exposes its
        status and result; wait on it outside this handler.

        Callbacks run independently. Failure in one does not undo the accepted
        changes or prevent others from running. Undo and redo do not replay these
        callbacks. Applications supply their own inverses for external work.
        """
        return self.responder.on_success(callback, name=name)

    async def present_form(
        self,
        form: FormLike[Any],
        *,
        key: str = "form",
        on_submit: SubmitHandler[Any] | None = None,
        mode: ActionMode | None = None,
        label: TextLike = "",
        record: HistoryRecorder | None = None,
    ) -> None:
        """Present a portable form through the dispatching frontend."""
        if self._invocation is not None:
            form = self._scope.form(form, on_submit=on_submit, mode=mode)
            on_submit = mode = None
        await self.responder.present_form(
            form,
            key=key,
            on_submit=on_submit,
            mode=mode,
            label=label,
            record=record,
        )

    def invalidate(self) -> None:
        """Request a redraw after presentation-only state changes."""
        self.responder.invalidate()


@dataclass(frozen=True, slots=True)
class PressEvent[ContextT = object](ActionEvent[ContextT]):
    """A button or equivalent action was pressed."""


@dataclass(frozen=True, slots=True)
class SelectionEvent[ContextT = object](ActionEvent[ContextT]):
    """A selection control submitted one or more values."""

    values: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class EntitySelectionEvent[ContextT = object](ActionEvent[ContextT]):
    """An entity selection submitted portable concrete references."""

    values: tuple[EntityRef, ...] = ()


@dataclass(frozen=True, slots=True)
class _SelectionChange[ValueT: Hashable, ContextT](ActionEvent[ContextT]):
    selected: tuple[ValueT, ...] = ()
    added: tuple[ValueT, ...] = ()
    removed: tuple[ValueT, ...] = ()

    @classmethod
    def from_selection(
        cls, event: ActionEvent[ContextT], previous: tuple[ValueT, ...], selected: tuple[ValueT, ...]
    ) -> Self:
        """Report changes in selection order while preserving the original interaction."""
        old, new = set(previous), set(selected)
        return event.recast(
            cls,
            selected,
            tuple(value for value in selected if value not in old),
            tuple(value for value in previous if value not in new),
        )


@dataclass(frozen=True, slots=True)
class ChoiceEvent[ContextT = object, KeyT: Key = str](_SelectionChange[KeyT, ContextT]):
    """A change to the selected option keys, which have the type they were drawn with."""


@dataclass(frozen=True, slots=True)
class EntityEvent[ContextT = object](_SelectionChange[EntityRef, ContextT]):
    """A change to the selected entity references."""


@dataclass(frozen=True, slots=True)
class ToggleEvent[ContextT = object](ActionEvent[ContextT]):
    """The reader requested a new boolean value."""

    value: bool = False


@dataclass(frozen=True, slots=True)
class ScaleEvent[ContextT = object](ActionEvent[ContextT]):
    """The reader picked one point on an ordinal scale."""

    value: int = 0


@dataclass(frozen=True, slots=True, kw_only=True)
class OpenEvent[ValueT, ContextT = object](ActionEvent[ContextT]):
    """The reader asked to open something: one of N entries, or one disclosure."""

    opened: ValueT


@dataclass(frozen=True, slots=True)
class NavigateEvent[ContextT = object](ActionEvent[ContextT]):
    destination: str = ""


@dataclass(frozen=True, slots=True)
class SubmitEvent[ContextT = object](ActionEvent[ContextT]):
    """A form attempt with parsed values, original attempted input, and validation issues.

    Values may be partial on invalid submissions; attempted retains the input needed
    for redisplay. Frontends use InvalidSubmitEvent when offering retry authority.
    """

    values: Mapping[str, object] = field(default_factory=dict)
    attempted: Mapping[str, object] = field(default_factory=dict)
    errors: tuple[FormIssue, ...] = ()
    changes: Mapping[str, object] = field(default_factory=dict)
    """Parsed answers changed since the form opened, across validation retries."""


@dataclass(frozen=True, slots=True, kw_only=True)
class InvalidSubmitEvent[ContextT = object](SubmitEvent[ContextT]):
    """An invalid attempt with partial values; retry authority ends when the handler returns."""

    _retry: Callable[[], Awaitable[None]] = field(repr=False, compare=False)

    async def retry(self) -> None:
        """Offer the same form again with the attempted input preserved."""
        await self._retry()


@dataclass(frozen=True, slots=True)
class ActionRequest:
    """One admitted mounted action supplied to application middleware.

    A render generation identifies the display from which a control was pressed.
    The rebased flag means an older press was accepted against the current binding;
    its handler may still fail, and a successful handler can be followed by delivery
    failure. Framework admission has already resolved
    the binding and generation before constructing this value.
    """

    event: ActionEvent
    key: str
    kind: InteractionKind
    mode: ActionMode
    submitted_generation: int | None
    active_generation: int
    context: TransactionContext
    rebased: bool = False


type ActionProceed = Callable[[], Awaitable[None]]


class ActionMiddleware(ABC):
    """Application-wide policy around an admitted mounted action.

    The middleware onion surrounds the handler's state transaction so it can observe and
    catch commit-time failures such as shared-state conflicts. State a middleware writes
    itself is therefore independent of the handler transaction and does not roll back with
    it. Middleware is a policy surface, not a component-state mutation surface, unless that
    independence is deliberate.
    """

    @abstractmethod
    async def dispatch(self, request: ActionRequest, proceed: ActionProceed) -> None:
        """Continue once through ``proceed``, or return to short-circuit."""


type ActionHandler[ContextT = object] = Callable[[ActionEvent[ContextT]], Awaitable[None]]
type PressHandler[ContextT = object] = Callable[[PressEvent[ContextT]], Awaitable[None]]
type SelectionHandler[ContextT = object] = Callable[[SelectionEvent[ContextT]], Awaitable[None]]
type EntitySelectionHandler[ContextT = object] = Callable[[EntitySelectionEvent[ContextT]], Awaitable[None]]


@dataclass(frozen=True, slots=True)
class ActionBinding[EventT: ActionEvent[Any] = Any]:
    """A callback and dispatch policy addressed by a planned control's action key.

    PlanResult carries these Python objects alongside its serializable Scene. A grouped
    select can represent several controls; routes maps each submitted option to its
    own binding so the frontend invokes the intended control's handler and policy.
    """

    key: str
    handler: Callable[[EventT], Awaitable[None]]
    mode: ActionMode = ActionMode.EXCLUSIVE
    routes: Mapping[str, ActionBinding[Any]] = field(default_factory=dict)
    guard: Guard | None = None
    """Admission checked by the frontend after the concurrency gate, before the handler."""
    guard_path: Path | None = field(default=None, kw_only=True)
    """Shared guard scope for controls representing one logical input."""
    busy: BusySpec | None = None
    """Interim presentation requested for a slow handler."""
    label: TextLike = ""
    """Control label also used for framework-created history entries."""
    record: HistoryRecorder | None = None
    """Reserve the action under its label unless the recorder overrides it."""

    def routed(self, values: tuple[str, ...]) -> ActionBinding[Any] | None:
        """Resolve a grouped control to its logical action binding."""
        if not self.routes:
            return self
        if len(values) != 1:
            return None
        return self.routes.get(values[0])


__all__ = [
    "ActionBinding",
    "ActionEvent",
    "ActionEventView",
    "ActionHandler",
    "ActionMiddleware",
    "ActionMode",
    "ActionProceed",
    "ActionRequest",
    "ActionResponder",
    "Actor",
    "BusySpec",
    "ChoiceEvent",
    "EntityEvent",
    "EntitySelectionEvent",
    "EntitySelectionHandler",
    "InteractionKind",
    "NavigateEvent",
    "OpenEvent",
    "PressEvent",
    "PressHandler",
    "ScaleEvent",
    "SelectionEvent",
    "SelectionHandler",
    "SubmitEvent",
    "ToggleEvent",
    "Visibility",
]
