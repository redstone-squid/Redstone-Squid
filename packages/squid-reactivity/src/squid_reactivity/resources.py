"""Cache asynchronous values and track the inputs their loaders read.

The @resource descriptor binds one Resource per model instance. Reading
status checks the inputs of the visible _ResourceView. Awaiting the
resource calls resolve(), which can also start or join a load in that view.

    Resource._committed                          shared view
    _TransactionEngine.resource_views[resource]  private view

Each view owns its status, dependencies and at most one active _Load.
Invalidation or replacement supersedes that attempt. Only the active
attempt can install a result, even if an earlier loader finishes later.

A private view can join the transaction as a participant. Explicit writes
enlist it immediately. For implicit loads the engine decides at prepare
time. The view's apply() installs the result and finalize() notifies readers.
"""

import asyncio
import uuid
from collections.abc import Awaitable, Callable, Generator, Iterable
from contextlib import contextmanager, nullcontext
from contextvars import ContextVar
from dataclasses import dataclass
from enum import StrEnum
from types import TracebackType
from typing import Any, Literal, Protocol, cast, overload, override

from squid_reactivity._access import (
    _READ_CONSISTENCY,
    SubscriptionSource,
    _active,
    _check_write,
    _current_transaction,
    _ReadConsistency,
)
from squid_reactivity._access import (
    ReactiveStateOwner as ReactiveStateOwner,
)
from squid_reactivity._cells import CellAddress, SubscriberRegistry, _Cell
from squid_reactivity._errors import AtomicResourcePending as AtomicResourcePending
from squid_reactivity._errors import ReactiveCycleError, ReactiveWriteError
from squid_reactivity._errors import ResourceNotReadyError as ResourceNotReadyError
from squid_reactivity._model import declared_cells
from squid_reactivity._runtime import _runtime
from squid_reactivity._tracking import (
    FRAME,
    Dependencies,
    _FirstReads,
    _ReactiveSource,
    _Revision,
    _WriteVersion,
    untracked,
)
from squid_reactivity._tracking import (
    AsyncBinding as AsyncBinding,
)
from squid_reactivity._tracking import (
    observe_async_bindings as observe_async_bindings,
)
from squid_reactivity.completion import Completion
from squid_reactivity.transactions import TransactionParticipant, TransactionView
from squid_reactivity.transactions._context import (
    Origin,
    current_origin,
    in_continuation,
)
from squid_reactivity.transactions._events import emit_async_event
from squid_reactivity.transactions._snapshots import ResourceEventSnapshot


@dataclass(frozen=True, slots=True)
class Ready[ValueT]:
    """A resource value that completed for its current dependencies."""

    value: ValueT


@dataclass(frozen=True, slots=True)
class Pending[ValueT]:
    """A resource waiting to load, optionally retaining its last ready value."""

    previous: Ready[ValueT] | None = None


@dataclass(frozen=True, slots=True)
class Failed[ValueT]:
    """A resource load that failed, optionally retaining its last ready value."""

    error: Exception
    previous: Ready[ValueT] | None = None


type ResourceStatus[ValueT] = Pending[ValueT] | Ready[ValueT] | Failed[ValueT]
type AtomicResourceStatus[ValueT] = Ready[ValueT] | Failed[ValueT]


def _previous[ValueT](status: ResourceStatus[ValueT]) -> Ready[ValueT] | None:
    if isinstance(status, Ready):
        return status
    return status.previous


class PendingMode(StrEnum):
    """Choose whether synchronous status exposes Pending or requires a ready value."""

    EXPLICIT = "explicit"
    ATOMIC = "atomic"


@overload
def resource[OwnerT: ReactiveStateOwner, ValueT](
    loader: Callable[[OwnerT], Awaitable[ValueT]],
    /,
    *,
    pending: Literal[PendingMode.ATOMIC],
) -> AtomicResourceDescriptor[OwnerT, ValueT]: ...


@overload
def resource[OwnerT: ReactiveStateOwner, ValueT](
    loader: Callable[[OwnerT], Awaitable[ValueT]],
    /,
    *,
    pending: PendingMode = PendingMode.EXPLICIT,
) -> ResourceDescriptor[OwnerT, ValueT]: ...


@overload
def resource[OwnerT: ReactiveStateOwner, ValueT](
    *,
    pending: Literal[PendingMode.ATOMIC],
) -> Callable[[Callable[[OwnerT], Awaitable[ValueT]]], AtomicResourceDescriptor[OwnerT, ValueT]]: ...


@overload
def resource[OwnerT: ReactiveStateOwner, ValueT](
    *,
    pending: PendingMode = PendingMode.EXPLICIT,
) -> Callable[[Callable[[OwnerT], Awaitable[ValueT]]], ResourceDescriptor[OwnerT, ValueT]]: ...


def resource(
    loader: Callable[[Any], Awaitable[Any]] | None = None,
    /,
    *,
    pending: PendingMode = PendingMode.EXPLICIT,
) -> Any:
    """Declare a cached asynchronous value whose inputs are tracked automatically.

    The loader's reactive reads become dependencies. When their versions change, a later
    read marks the resource pending. Await the bound resource to load its value, or call
    resolve() to load and inspect its status. Loaders may repeat and obsolete results
    may be discarded; use operations for explicitly started effects.

    EXPLICIT mode exposes Pending, Ready, or Failed status. ATOMIC mode uses the last ready
    value while reloading and raises AtomicResourcePending when no value is available.
    A caller can use that exception to load required inputs before retrying a computation.
    """

    def decorate(
        function: Callable[[Any], Awaitable[Any]],
    ) -> ResourceDescriptor[ReactiveStateOwner, Any] | AtomicResourceDescriptor[ReactiveStateOwner, Any]:
        descriptor = AtomicResourceDescriptor if pending is PendingMode.ATOMIC else ResourceDescriptor
        return descriptor(function)

    return decorate if loader is None else decorate(loader)


class Resource[ValueT](AsyncBinding[ResourceStatus[ValueT]], _ReactiveSource, SubscriptionSource):
    """A cached asynchronous value with tracked inputs and synchronous status access.

    Reading status never starts a load. Await the resource for its value or call
    resolve() for its status. Concurrent callers in the same view share a load.
    Keep loaders safe to repeat when their inputs change.
    """

    def __init__(
        self,
        owner: ReactiveStateOwner,
        loader: Callable[[], Awaitable[ValueT]],
        *,
        name: str,
        address: CellAddress | None = None,
    ) -> None:
        self._loader = loader
        self._label = name
        self._reactive_subscribers: SubscriberRegistry = {}
        self._address = address if address is not None else CellAddress(self, "status")
        self._owner = owner
        self._version_cell = _Cell[None](address=self._address)
        self._committed = _ResourceView(self, Pending(), declared_cells(owner))

    @property
    def version(self) -> int:
        """Revision visible in the caller's transaction."""
        return int(self._view().revision)

    def _view(self) -> _ResourceView[ValueT]:
        current = _active()
        committed = self._committed
        if current is None:
            return committed
        local = current.resource_views.get(self)
        if local is None or (not local.dirty and local.superseded):
            # A private recheck may discover staged inputs. It must never invalidate
            # the committed cache or cancel a loader running in another task.
            local = _ResourceView(self, committed.status, committed.watched)
            current.resource_views[self] = local
        return local

    def _write_view(self) -> _ResourceView[ValueT]:
        _check_write(self._owner, self.address.name)
        current = _current_transaction()
        if current is None:
            if in_continuation():
                message = "a result callback or change listener must open a transaction to change a resource"
                raise ReactiveWriteError(message)
            return self._committed
        view = current.enlist(self, self._view)
        current.participant_writes.add(self._version_cell)
        return view

    @override
    def __str__(self) -> str:
        return self._label

    @property
    @override
    def address(self) -> CellAddress:
        return self._address

    @property
    def status(self) -> ResourceStatus[ValueT]:
        """Return the status, marking it pending if a dependency changed."""
        view = self._view()
        view.recheck()
        self.track()
        return view.status

    @property
    def latest_ready(self) -> Ready[ValueT] | None:
        """Return the last successful result, including during a refresh or after failure.

        A successful empty result is still Ready(None). Like status, this read
        raises on a pending atomic resource with no previous result.
        """
        return _previous(self.status)

    @property
    def latest_value(self) -> ValueT:
        """Return the last successful value, including during a refresh or after a failure.

        Raises ResourceNotReadyError if nothing has loaded yet.
        """
        if (ready := self.latest_ready) is None:
            message = f"resource {self._label!r} has not loaded yet"
            raise ResourceNotReadyError(message)
        return ready.value

    @property
    def value(self) -> ValueT:
        """Return a ready value or raise ResourceNotReadyError.

        A read that would depend on the currently running loader raises
        ReactiveCycleError instead. This property does not wait for a load.
        """
        status = self.status
        if isinstance(status, Ready):
            return status.value
        # Reading the value of a resource whose loader you are inside is a cycle, not bad
        # luck: it cannot become ready while it is waiting on you. Say that, rather than
        # reporting a pending resource and leaving the ring to be worked out.
        path = FRAME.get().cycle_path(self)
        if path is not None:
            raise ReactiveCycleError(path)
        message = f"resource {self._label!r} is {type(status).__name__.lower()}, not ready"
        raise ResourceNotReadyError(message)

    @property
    @override
    def pending(self) -> bool:
        """Whether this resource currently requests settlement."""
        return isinstance(self.status, Pending)

    def __await__(self) -> Generator[Any, None, ValueT]:
        """Load the resource if needed, then return its value or raise its error.

        A resource loader may await another resource and track it as a dependency. Tracking
        happens after loading so the caller records the version it actually receives.
        Synchronous consumers can inspect status or value instead.
        """
        return self._awaited().__await__()

    @override
    async def resolve(self) -> ResourceStatus[ValueT]:
        """Load or join the current pending generation and return its status.

        A change during loading can leave the result pending. The caller can
        retry without publishing or consuming a value from obsolete inputs.
        """
        view = self._view()
        view.recheck()
        if isinstance(view.status, Pending):
            with FRAME.get().settling(self):
                await view.load()
            # A child task may outlive its transaction. In that case return
            # the committed status instead of a result from a discarded view.
            view = self._view()
            view.recheck()
        self.track()
        return view.status

    async def reload(self) -> ResourceStatus[ValueT]:
        """Request and settle a fresh value under the caller's task."""
        self.invalidate()
        return await self.resolve()

    def replace(self, value: ValueT) -> None:
        """Supply a value and supersede any load in progress.

        Inside a transaction, its reads see the staged replacement while other readers
        keep seeing the committed value. Rollback discards the replacement. Outside a
        transaction, the value is installed immediately.
        """
        self._write_view().replace(value)

    def invalidate(self) -> None:
        """Request a fresh value while retaining the last successful one."""
        self._write_view().invalidate(explicit=True)

    def observe(self) -> None:
        """Include an already bound resource in the current async binding collection."""
        FRAME.get().observe(self)

    def track(self) -> None:
        """Record this resource and its version as a dependency of the current reader."""
        FRAME.get().record(self, self._view().revision)
        current = _active()
        policy = _READ_CONSISTENCY.get()
        if current is None or policy is _ReadConsistency.RELAXED:
            return

        # A warm cache must contribute the same read checks as running the
        # loader. Follow the validated graph without recording extra dependencies.
        strong = policy is _ReadConsistency.STRONG
        remaining: list[_ReactiveSource] = [self]
        seen: set[_ReactiveSource] = set()
        while remaining:
            source = remaining.pop()
            if source in seen:
                continue
            seen.add(source)
            if isinstance(source, Resource):
                view = source._view()
                if not view.explicit:
                    current.observe(source._version_cell, strong=strong, version=view.base_version)
                if view.change == "replace" or isinstance(view.status, Pending):
                    continue
            elif isinstance(source, _Cell):
                if source.address is not None and current.staged(source) is None:
                    current.observe(source, strong=strong)
                continue
            remaining.extend(source.dependencies())

    @override
    def dependencies(self) -> Iterable[_ReactiveSource]:
        return self._view().watched.sources

    @override
    def validated_version(self) -> _Revision:
        """Recheck dependencies without starting a load."""
        view = self._view()
        view.recheck()
        return view.revision

    def _notify(self) -> None:
        with _runtime.hold(), untracked():
            self.address.publish()

    async def _awaited(self) -> ValueT:
        status = await self.resolve()
        if isinstance(status, Failed):
            raise status.error
        if isinstance(status, Ready):
            return status.value
        message = f"resource {self._label!r} did not settle"
        raise _SupersededLoad(message)


class _SupersededLoad(ResourceNotReadyError):
    """A parent awaiting a superseded load must stay pending too."""


type _Change = Literal["load", "refresh", "replace"]


class _ResourceView[ValueT](TransactionParticipant[_WriteVersion | None]):
    """Keep a cache and decide which changes can publish to the committed view."""

    def __init__(self, resource: Resource[ValueT], status: ResourceStatus[ValueT], inputs: Dependencies) -> None:
        self.resource = resource
        self.status = status
        self._inputs = inputs
        self.base_version = resource._version_cell.version
        self.revision = resource._version_cell.revision
        self._loading: _Load | None = None
        self._generation = (uuid.uuid7(), current_origin())
        self._rechecking = False
        # A cache fill yields to a newer commit. A refresh or replacement is
        # an explicit write, even if a refresh subsequently runs a loader.
        self.change: _Change | None = None

    @property
    def explicit(self) -> bool:
        return self.change in ("refresh", "replace")

    @property
    def dirty(self) -> bool:
        return self.change is not None or self._loading is not None

    @property
    def superseded(self) -> bool:
        return not self.explicit and self.resource._version_cell.version != self.base_version

    @property
    def watched(self) -> Dependencies:
        return self._loading.inputs if self._loading is not None else self._inputs

    def recheck(self) -> None:
        """Mark the resource pending when any dependency version changes.

        Reads and participant preparation can both trigger a check. Stop
        recursive checks here so resolve() can report cycles during loading.
        """
        if self.change == "replace" or self._rechecking or (self._loading is None and isinstance(self.status, Pending)):
            return
        self._rechecking = True
        try:
            moved = not self.watched._current(self.resource, self.resource._label)
        finally:
            self._rechecking = False
        if moved:
            self.invalidate(explicit=False)

    def invalidate(self, *, explicit: bool) -> None:
        self._new_generation()
        self._install(Pending(_previous(self.status)), "refresh" if explicit else None)

    def replace(self, value: ValueT) -> None:
        # Private replacements take their baseline at prepare, after all writes.
        baseline = self.watched.rebased() if self is self.resource._committed else None
        self._new_generation()
        if baseline is not None:
            self._inputs = baseline
        self._install(Ready(value), "replace")

    def _install(self, status: ResourceStatus[ValueT], change: _Change | None) -> None:
        """Advance the view. A lazy dependency check changes no publication intent."""
        self.status = status
        if self is self.resource._committed:
            cell = self.resource._version_cell
            cell.touch()
            self.revision = cell.revision
            if change is not None:
                self.resource._notify()
        else:
            if change in ("refresh", "replace") or self.change is None:
                self.change = change
            self.revision = _WriteVersion(int(self.revision) + 1)
            _runtime.bump_epoch()

    async def load(self) -> None:
        revision = self.revision
        while self._loading is not None:
            await self._loading.completion.wait()
            if self.revision != revision:
                return
            # The owner was cancelled. A remaining waiter may take over.

        load = self._loading = _Load()
        await load.completion.run(lambda: self._execute_load(load), lambda: None)

    async def _execute_load(self, load: _Load) -> None:
        generation = self._generation
        self._emit_generation("started", generation)
        try:
            result = await load.run(self.resource, _previous(self.status))
            if result is None:
                self._emit_generation("abandoned", generation)
                return

            # A dependency may have changed without anyone reading the pending resource.
            if self._loading is load:
                self.recheck()
            if self._loading is not load:
                self._emit_generation("superseded", generation)
                return

            self._loading = None
            self._inputs = load.inputs
            self._install(result, "load")
            if isinstance(result, Failed):
                self._emit_generation("failed", generation, result.error)
            else:
                self._emit_generation("ready", generation)
        except asyncio.CancelledError as error:
            self._emit_generation("cancelled", generation, error)
            raise
        finally:
            if self._loading is load:
                self._loading = None

    def _new_generation(self) -> None:
        if self._loading is not None:
            # Keep the known inputs for a later replacement, but ignore all
            # further reads by an obsolete loader that is still running.
            load, self._loading = self._loading, None
            self._inputs = Dependencies(load.inputs.sources.copy())
            load.supersede()
        self._generation = (uuid.uuid7(), current_origin())

    def _emit_generation(
        self,
        status: str,
        generation: tuple[uuid.UUID, Origin],
        error: BaseException | None = None,
    ) -> None:
        identity, origin = generation
        with untracked():
            emit_async_event(
                ResourceEventSnapshot,
                identity,
                origin,
                self.resource._label,
                status,
                error,
            )

    @override
    def prepare(self, view: TransactionView) -> _WriteVersion | None:
        if self.change == "replace":
            self._inputs = self.watched.rebased()
        else:
            self.recheck()
        if not self.explicit and isinstance(self.status, Pending):
            return None
        assert isinstance(self.revision, _WriteVersion)
        return self.revision

    @override
    def describe_change(self, prepared: _WriteVersion | None) -> None:
        return None

    @override
    def apply(self, prepared: _WriteVersion | None) -> None:
        if prepared is not None:
            committed = self.resource._committed
            committed._new_generation()
            committed.status = self.status
            committed._inputs = self._inputs
            cell = self.resource._version_cell
            prepared.number = max(prepared.number, cell.version + 1)
            committed.revision = cell.revision = prepared
            _runtime.bump_epoch()

    @override
    def finalize(self, prepared: _WriteVersion | None) -> None:
        if prepared is not None:
            self.resource._notify()

    @override
    def abort(self, prepared: _WriteVersion | None, cause: BaseException) -> None:
        """Discard the private cache with the transaction."""


class _Load:
    """Collect inputs for one attempt and share its Completion with waiting callers."""

    __slots__ = ("completion", "inputs", "scope")

    def __init__(self) -> None:
        factory = _LOAD_SCOPE_FACTORY.get()
        self.scope = factory() if factory is not None else None
        self.completion = Completion[None]()
        self.inputs = _FirstReads()

    def supersede(self) -> None:
        if self.scope is not None:
            self.scope.cancel()
        self.completion.resolve(None)

    async def run[ValueT](
        self, resource: Resource[ValueT], previous: Ready[ValueT] | None
    ) -> Ready[ValueT] | Failed[ValueT] | None:
        """Return a settled result, or None if this attempt was abandoned."""
        scope = self.scope if self.scope is not None else nullcontext()
        try:
            with FRAME.get().collecting(self.inputs, loading=resource), scope:
                while True:
                    try:
                        return Ready(await resource._loader())
                    except AtomicResourcePending as pending:
                        # Retry even on failure so the loader can handle the error.
                        # Only the final run defines its inputs.
                        if isinstance(await pending.resource.resolve(), Pending):
                            return None
                        self.inputs.sources.clear()
        except _SupersededLoad:
            return None
        except Exception as error:
            return Failed(error, previous)
        # The scope suppressed its own cancellation.
        return None


class LoadScope(Protocol):
    """A cancellation scope entered in the task running one load.

    Cancel stops a superseded loader. Exiting the scope must suppress only
    cancellation raised by that scope. Applications can supply anyio.CancelScope
    without making this package depend on anyio.
    """

    __slots__ = ()

    def __enter__(self) -> object: ...

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> bool | None: ...

    def cancel(self) -> None: ...


_LOAD_SCOPE_FACTORY: ContextVar[Callable[[], LoadScope] | None] = ContextVar(
    "squid_reactivity_load_abandonment", default=None
)
"""Cancellation-scope factory inherited by nested resource awaits and child tasks.

The first caller that starts a load supplies the factory; the load retains the resulting
scope until completion. Joiners do not replace it. Keep the factory scoped because a loader
can await resources unknown to its caller; passing policy only to the outer resolve would
leave those nested loads uncancellable. None preserves the dependency-free default.
"""


@contextmanager
def abandon_superseded_loads(scope: Callable[[], LoadScope]) -> Generator[None]:
    """Install cancellation scopes for loads started within this context.

    The factory is consulted when loading starts, not when the resource is
    created. Child tasks inherit it through the context. Each superseded load
    is cancelled through its own scope.

    Without a factory, obsolete loaders run to completion and their results are
    discarded. Loaders must be safe to repeat or abandon in either mode.
    """
    with _LOAD_SCOPE_FACTORY.set(scope):
        yield


class AtomicResource[ValueT](Resource[ValueT]):
    """Expose Ready or Failed status, using the last ready value while loading.

    When pending without a previous value, reading status raises AtomicResourcePending.
    The pending property still reports whether a load is needed, and resolve() can load it.

    A caller running a synchronous computation catches AtomicResourcePending,
    resolves the resource, and retries. Other callers can await it directly.
    """

    @property
    @override
    def status(self) -> AtomicResourceStatus[ValueT]:
        status = super().status
        if isinstance(status, Pending):
            if status.previous is not None:
                return status.previous
            raise AtomicResourcePending(self)
        return status

    @property
    @override
    def pending(self) -> bool:
        """Whether this resource still needs settlement without exposing pending state."""
        return isinstance(super().status, Pending)

    @override
    async def reload(self) -> AtomicResourceStatus[ValueT]:
        self.invalidate()
        status = await self.resolve()
        if isinstance(status, Pending):
            message = f"atomic resource {self._label!r} did not settle"
            raise ResourceNotReadyError(message)
        return status


class ResourceDescriptor[OwnerT: ReactiveStateOwner, ValueT]:
    """Bind a loader once per model instance.

    Subclasses can specialize resource_type and narrow the instance return
    type of __get__ without changing caching or dependency observation.
    """

    resource_type: type[Resource[Any]] = Resource

    def __init__(self, loader: Callable[[OwnerT], Awaitable[ValueT]]) -> None:
        self.loader = loader
        self.public_name = loader.__name__
        self._name = f"__resource_{id(self)}"

    def __set_name__(self, owner: type, name: str) -> None:
        self.public_name = name

    @overload
    def __get__(self, instance: None, owner: type | None = None) -> ResourceDescriptor[OwnerT, ValueT]: ...

    @overload
    def __get__(self, instance: OwnerT, owner: type | None = None) -> Resource[ValueT]: ...

    def __get__(
        self, instance: OwnerT | None, owner: type | None = None
    ) -> ResourceDescriptor[OwnerT, ValueT] | Resource[ValueT]:
        if instance is None:
            return self
        bound = instance.__dict__.get(self._name)
        if bound is None:
            bound = self.resource_type(
                instance,
                lambda: self.loader(instance),
                name=f"{type(instance).__name__}.{self.public_name}",
                address=CellAddress(instance, self.public_name),
            )
            instance.__dict__[self._name] = bound
        bound.observe()
        return bound


class AtomicResourceDescriptor[OwnerT: ReactiveStateOwner, ValueT](ResourceDescriptor[OwnerT, ValueT]):
    """Bind an atomic resource. Overrides __get__ only to narrow its type."""

    resource_type = AtomicResource

    @overload
    def __get__(self, instance: None, owner: type | None = None) -> AtomicResourceDescriptor[OwnerT, ValueT]: ...

    @overload
    def __get__(self, instance: OwnerT, owner: type | None = None) -> AtomicResource[ValueT]: ...

    @override
    def __get__(
        self, instance: OwnerT | None, owner: type | None = None
    ) -> AtomicResourceDescriptor[OwnerT, ValueT] | AtomicResource[ValueT]:
        if instance is None:
            return self
        return cast(AtomicResource[ValueT], super().__get__(instance, owner))
