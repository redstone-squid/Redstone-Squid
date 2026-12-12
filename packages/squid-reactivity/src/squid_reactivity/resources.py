"""Cache asynchronous values and invalidate them when their reactive inputs change.

A resource exposes Pending, Ready, or Failed status synchronously. Reading status
never starts I/O; await the resource or call resolve() to load it. Reads performed
by the loader become dependencies, so changed inputs make a later read request
a new value.

Each invalidation or replacement starts a generation. Only a load for the current
generation can install its result, preventing old requests from overwriting new data.
A caller can discover the resources a synchronous computation read and resolve them afterward.
"""

import asyncio
import uuid
from collections.abc import Awaitable, Callable, Generator, Iterable
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from enum import StrEnum
from types import TracebackType
from typing import Any, Literal, Protocol, cast, overload, override

from squid_reactivity._access import (
    _READ_CONSISTENCY,
    ReactiveStateOwner,
    SubscriptionSource,
    _active,
    _check_write,
    _current_transaction,
    _ReadConsistency,
)
from squid_reactivity._cells import _MISSING, CellAddress, SubscriberRegistry, _Cell, _Missing
from squid_reactivity._errors import AtomicResourcePending as AtomicResourcePending
from squid_reactivity._errors import ReactiveCycleError, ReactiveWriteError
from squid_reactivity._errors import ResourceNotReadyError as ResourceNotReadyError
from squid_reactivity._model import declared_cells
from squid_reactivity._runtime import _runtime
from squid_reactivity._tracking import (
    FRAME,
    Dependencies,
    _LoadInputs,
    _ReactiveSource,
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


class PendingMode(StrEnum):
    """Choose whether synchronous status exposes Pending or requires a ready value."""

    EXPLICIT = "explicit"
    ATOMIC = "atomic"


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


class _NoAbandonment(LoadScope):
    """Let superseded loaders finish when no cancellation scope is installed."""

    __slots__ = ()

    @override
    def __enter__(self) -> _NoAbandonment:
        return self

    @override
    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> bool:
        return False

    @override
    def cancel(self) -> None:
        """Leave the loader running; its obsolete result will be discarded."""


_NO_LOAD_SCOPE_FACTORY = _NoAbandonment()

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


def _load_scope() -> LoadScope:
    factory = _LOAD_SCOPE_FACTORY.get()
    return _NO_LOAD_SCOPE_FACTORY if factory is None else factory()


class Resource[ValueT](AsyncBinding[ResourceStatus[ValueT]], _ReactiveSource, SubscriptionSource):
    """A cached asynchronous value with tracked inputs and synchronous status access.

    Reading status never starts a load. Await the resource to obtain its value, or call
    resolve() to obtain its status. Concurrent callers share the current load. Changes
    to inputs read by the loader make a later dependency check mark the resource pending.

    Loaders may run again or have their results discarded. Use operations for explicitly
    started effects that should not repeat merely because a dependency changed.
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
        self._revision = 0
        self._version_cell = _Cell[None](address=self._address)
        self._committed = _ResourceView(self, Pending(), declared_cells(owner), 0)

    @property
    def version(self) -> int:
        """Revision visible in the caller's transaction."""
        return self._view().version

    def _view(self) -> _ResourceView[ValueT]:
        current = _active()
        committed = self._committed
        if current is None:
            return committed
        local = current.resource_views.get(self)
        if local is None or (not local.dirty and local.base_version != committed.version):
            # A private recheck may discover staged inputs. It must never invalidate
            # the committed cache or cancel a loader running in another task.
            local = _ResourceView(self, committed.status, committed.watched, committed.version)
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
        view.explicit = True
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
            view.recheck()
        # A cache fill is optional. Only the owner can publish it, and only
        # after it settles. A cancelled load leaves no participant behind.
        current = _active()
        if current is not None and current.writable() and not current.readonly and view.loaded:
            current.enlist(self, self._view)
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
        view = self._write_view()
        view.replace(value)

    def invalidate(self) -> None:
        """Request a fresh value while retaining the last successful one."""
        self._write_view().invalidate(notify=True)

    def track(self) -> None:
        """Record this resource and its version as a dependency of the current reader."""
        FRAME.get().record(self, self.version)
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
                if view._replacement or isinstance(view.status, Pending):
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
    def validated_version(self) -> int:
        """Recheck dependencies without starting a load."""
        view = self._view()
        view.recheck()
        return view.version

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


class _ResourceView[ValueT](TransactionParticipant[bool]):
    """One cache and its in-flight load, either committed or local to a transaction."""

    def __init__(
        self, resource: Resource[ValueT], status: ResourceStatus[ValueT], inputs: Dependencies, version: int
    ) -> None:
        self.resource = resource
        self.status = status
        self._inputs = inputs
        self.base_version = self.version = version
        self._loading: _Load[ValueT] | None = None
        self._request_token = 0
        self._generation = (uuid.uuid7(), current_origin())
        self._rechecking = False
        self.explicit = False
        self._replacement = False
        self.loaded = False

    @property
    def dirty(self) -> bool:
        return self.explicit or self.loaded or self._loading is not None

    @property
    def superseded(self) -> bool:
        return not self.explicit and self.resource._committed.version != self.base_version

    @property
    def watched(self) -> Dependencies:
        return self._loading.inputs if self._loading is not None else self._inputs

    @override
    def prepare(self, view: TransactionView) -> bool:
        # A cache fill must not overwrite a newer committed generation. Explicit
        # writes follow normal last-writer semantics.
        if self.superseded:
            return False
        if self._replacement:
            self._inputs = self.watched.rebased()
        else:
            self.recheck()
        return self.explicit or not isinstance(self.status, Pending)

    @override
    def describe_change(self, prepared: bool) -> None:
        return None

    @override
    def apply(self, prepared: bool) -> None:
        if prepared:
            committed = self.resource._committed
            committed._new_generation()
            committed.status = self.status
            committed._inputs = self._inputs
            committed.version = self.version
            self.resource._version_cell.version = self.version
            _runtime.bump_epoch()

    @override
    def finalize(self, prepared: bool) -> None:
        if prepared:
            self.resource._notify()

    @override
    def abort(self, prepared: bool | None, cause: BaseException) -> None:
        """Discard the private cache with the transaction."""

    def recheck(self) -> None:
        """Mark the resource pending when any dependency version changes.

        Dependencies are checked on read rather than at commit. Recursive checks
        stop at this resource while it is already checking; resolve detects and
        reports dependency cycles when a loader runs.
        """
        if self._replacement or self._rechecking or (self._loading is None and isinstance(self.status, Pending)):
            return
        self._rechecking = True
        try:
            moved = not self.watched._current(self.resource, self.resource._label)
        finally:
            self._rechecking = False
        if moved:
            self.invalidate(notify=False)

    def invalidate(self, *, notify: bool) -> None:
        self._replacement = False
        self._new_generation()
        self.status = Pending(_previous(self.status))
        self._moved()
        if notify:
            self._notify()

    def replace(self, value: ValueT) -> None:
        baseline = None if self.explicit else self.watched.rebased()
        self._new_generation()
        self._replacement = self.explicit
        if baseline is not None:
            self._inputs = baseline
        self.status = Ready(value)
        self._moved()
        self._notify()

    def _moved(self) -> None:
        # Distinct revisions even for concurrent overlays derived from the same
        # committed state. Nested resources retain these revisions after commit.
        self.resource._revision += 1
        self.version = self.resource._revision
        if self is self.resource._committed:
            self.resource._version_cell.version = self.version
        _runtime.bump_epoch()

    def _notify(self) -> None:
        if self is self.resource._committed:
            self.resource._notify()

    async def load(self) -> ResourceStatus[ValueT]:
        token = self._request_token
        while self._loading is not None:
            await self._loading.completion.wait()
            if self._request_token != token or not isinstance(self.status, Pending):
                return self.status
            # The owner was cancelled. A remaining waiter may take over.

        completion: Completion[ResourceStatus[ValueT]] = Completion()
        load = _Load(token, completion, _load_scope())
        self._loading = load
        return await completion.run(lambda: self._execute_load(load), lambda: self.status)

    async def _execute_load(self, load: _Load[ValueT]) -> ResourceStatus[ValueT]:
        token = load.token
        generation = self._generation
        self._emit_generation("started", generation)
        try:
            try:
                with FRAME.get().collecting(load.inputs, loading=self.resource):
                    value = await load.run(self.resource._loader)
            except asyncio.CancelledError as error:
                self._emit_generation("cancelled", generation, error)
                raise
            except Exception as error:
                result: Ready[ValueT] | Failed[ValueT] = Failed(error, _previous(self.status))
            else:
                if isinstance(value, _Missing):
                    self._emit_generation("abandoned", generation)
                    return self.status
                result = Ready(value)

            # A dependency may have changed without anyone reading the pending resource.
            if token == self._request_token:
                self.recheck()
            if token != self._request_token:
                self._emit_generation("superseded", generation)
                return self.status

            self._loading = None
            self._inputs = load.inputs
            self.loaded = True
            self.status = result
            self._moved()
            self._notify()
            if isinstance(result, Failed):
                self._emit_generation("failed", generation, result.error)
            else:
                self._emit_generation("ready", generation)
        finally:
            if self._loading is load:
                self._loading = None
        return self.status

    def _new_generation(self) -> None:
        self._request_token += 1
        if self._loading is not None:
            # Keep the known inputs for a later replacement, but ignore all
            # further reads by an obsolete loader that is still running.
            load, self._loading = self._loading, None
            self._inputs = Dependencies(load.inputs.sources.copy())
            load.scope.cancel()
            load.completion.resolve(self.status)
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


class _ResourceDescriptor[OwnerT: ReactiveStateOwner, ValueT]:
    """Bind a loader to a separate resource on each model instance."""

    _reactive_resource_descriptor = True
    _kind: type[Resource[Any]] = Resource

    def __init__(self, loader: Callable[[OwnerT], Awaitable[ValueT]]) -> None:
        self.loader = loader
        self.public_name = loader.__name__
        self._name = ""

    def __set_name__(self, owner: type, name: str) -> None:
        self.public_name = name
        self._name = f"__resource_{name}"

    @overload
    def __get__(self, instance: None, owner: type | None = None) -> _ResourceDescriptor[OwnerT, ValueT]: ...

    @overload
    def __get__(self, instance: OwnerT, owner: type | None = None) -> Resource[ValueT]: ...

    def __get__(
        self, instance: OwnerT | None, owner: type | None = None
    ) -> _ResourceDescriptor[OwnerT, ValueT] | Resource[ValueT]:
        if instance is None:
            return self
        bound = instance.__dict__.get(self._name)
        if bound is None:
            bound = self._kind(
                instance,
                lambda: self.loader(instance),
                name=f"{type(instance).__name__}.{self.public_name}",
                address=CellAddress(instance, self.public_name),
            )
            instance.__dict__[self._name] = bound
        FRAME.get().observe(bound)
        return bound


class _AtomicResourceDescriptor[OwnerT: ReactiveStateOwner, ValueT](_ResourceDescriptor[OwnerT, ValueT]):
    """Bind an atomic resource. Overrides __get__ only to narrow its type."""

    _kind = AtomicResource

    @overload
    def __get__(self, instance: None, owner: type | None = None) -> _AtomicResourceDescriptor[OwnerT, ValueT]: ...

    @overload
    def __get__(self, instance: OwnerT, owner: type | None = None) -> AtomicResource[ValueT]: ...

    @override
    def __get__(
        self, instance: OwnerT | None, owner: type | None = None
    ) -> _AtomicResourceDescriptor[OwnerT, ValueT] | AtomicResource[ValueT]:
        if instance is None:
            return self
        return cast(AtomicResource[ValueT], super().__get__(instance, owner))


@overload
def resource[OwnerT: ReactiveStateOwner, ValueT](
    loader: Callable[[OwnerT], Awaitable[ValueT]],
    /,
    *,
    pending: Literal[PendingMode.ATOMIC],
) -> _AtomicResourceDescriptor[OwnerT, ValueT]: ...


@overload
def resource[OwnerT: ReactiveStateOwner, ValueT](
    loader: Callable[[OwnerT], Awaitable[ValueT]],
    /,
    *,
    pending: PendingMode = PendingMode.EXPLICIT,
) -> _ResourceDescriptor[OwnerT, ValueT]: ...


@overload
def resource[OwnerT: ReactiveStateOwner, ValueT](
    *,
    pending: Literal[PendingMode.ATOMIC],
) -> Callable[[Callable[[OwnerT], Awaitable[ValueT]]], _AtomicResourceDescriptor[OwnerT, ValueT]]: ...


@overload
def resource[OwnerT: ReactiveStateOwner, ValueT](
    *,
    pending: PendingMode = PendingMode.EXPLICIT,
) -> Callable[[Callable[[OwnerT], Awaitable[ValueT]]], _ResourceDescriptor[OwnerT, ValueT]]: ...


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
    ) -> _ResourceDescriptor[ReactiveStateOwner, Any] | _AtomicResourceDescriptor[ReactiveStateOwner, Any]:
        descriptor = _AtomicResourceDescriptor if pending is PendingMode.ATOMIC else _ResourceDescriptor
        return descriptor(function)

    return decorate if loader is None else decorate(loader)


class _Load[ValueT]:
    """Keep one load's dependencies, cancellation scope, and completion signal.

    A superseded loader may continue running until cancellation reaches it, or
    until completion when no cancellation scope exists. Its tracked reads must
    remain separate from the next load's reads. Only the load whose token is
    still current installs its dependencies on the resource.
    """

    __slots__ = ("completion", "inputs", "scope", "token")

    def __init__(
        self,
        token: int,
        completion: Completion[ResourceStatus[ValueT]],
        scope: LoadScope,
    ) -> None:
        self.token = token
        self.completion = completion
        self.scope = scope
        self.inputs = _LoadInputs()

    async def run(self, loader: Callable[[], Awaitable[ValueT]]) -> ValueT | _Missing:
        with self.scope:
            while True:
                try:
                    return await loader()
                except _SupersededLoad:
                    return _MISSING
                except AtomicResourcePending as pending:
                    # Retry even on failure so the loader can handle the error.
                    # Only the final run defines its inputs.
                    if isinstance(await pending.resource.resolve(), Pending):
                        return _MISSING
                    self.inputs.sources.clear()
        # The scope suppressed its own cancellation.
        return _MISSING


def _previous[ValueT](status: ResourceStatus[ValueT]) -> Ready[ValueT] | None:
    if isinstance(status, Ready):
        return status
    return status.previous
