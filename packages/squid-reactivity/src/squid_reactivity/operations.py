"""Start asynchronous work explicitly and observe its progress and outcome.

An operation definition is reusable; each start() creates a separate execution.
Awaiting that execution runs or joins its loader in the caller's task. Progress and
terminal outcomes notify dependent consumers. An execution can open a causally linked
transaction through start_transaction() to publish changes to reactive models.
"""

import asyncio
import uuid
from collections.abc import Awaitable, Callable, Coroutine, Generator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, overload, override

from squid_reactivity._async_values import AsyncBinding, _observe
from squid_reactivity._cells import Signal
from squid_reactivity._evaluation import settling
from squid_reactivity._frame import FRAME
from squid_reactivity.completion import Completion
from squid_reactivity.diagnostics import (
    OperationEventSnapshot,
    emit_causal_event,
    has_event_observers,
)
from squid_reactivity.transactions import fresh_transaction
from squid_reactivity.transactions._context import (
    CausalRef,
    ExceptionReport,
    TransactionContext,
    TransactionId,
    TransactionPurpose,
    causal_scope,
)


@dataclass(frozen=True, slots=True)
class OperationContext:
    """Identify an execution and the transaction or event that caused it."""

    execution_id: uuid.UUID
    cause: CausalRef | None
    root_transaction_id: TransactionId | None
    name: str

    def causal_ref(self) -> CausalRef:
        return CausalRef("operation", str(self.execution_id))


@dataclass(frozen=True, slots=True)
class Pending[ProgressT]:
    """An operation execution that has not reached a terminal outcome."""

    progress: ProgressT


@dataclass(frozen=True, slots=True)
class Succeeded[ValueT]:
    """An operation execution that returned a value."""

    value: ValueT


@dataclass(frozen=True, slots=True)
class Failed[ProgressT]:
    """An operation execution that raised an ordinary exception."""

    error: Exception
    progress: ProgressT


@dataclass(frozen=True, slots=True)
class Cancelled[ProgressT]:
    """An operation execution whose owning task was cancelled."""

    progress: ProgressT


type OperationStatus[ValueT, ProgressT] = (
    Pending[ProgressT] | Succeeded[ValueT] | Failed[ProgressT] | Cancelled[ProgressT]
)


class ProgressReporter[ProgressT]:
    """Update the progress exposed by an operation execution."""

    def __init__(self, execution: OperationExecution[Any, ProgressT]) -> None:
        self._execution = execution

    def report(self, value: ProgressT) -> None:
        """Replace the current progress value and notify dependent consumers."""
        self._execution._set_progress(value)


class _ReadDiscarded(Exception):
    pass


class PreparedRead[ValueT]:
    """A read that a host may start early and an operation consumes on demand.

    The host owns the reservation and its worker. Releasing it drops the result.
    A concurrent consumer retries if the host abandoned an unfinished read.
    """

    def __init__(self, load: Callable[[], Awaitable[ValueT]]) -> None:
        self._load = load
        self._pending: asyncio.Future[ValueT] | None = None

    @contextmanager
    def reserve(self) -> Generator[Callable[[], Coroutine[Any, Any, None]] | None]:
        """Yield the fetch worker to its owner. Join or cancel it before leaving the scope."""
        if self._pending is not None:
            yield None
            return
        future: asyncio.Future[ValueT] = asyncio.get_running_loop().create_future()
        self._pending = future

        async def fetch() -> None:
            try:
                value = await self._load()
            except asyncio.CancelledError:
                self._pending = None
                future.set_exception(_ReadDiscarded())
                future.exception()
                raise
            except Exception as error:
                future.set_exception(error)
                future.exception()  # A failed delivery may never consume this read.
            else:
                future.set_result(value)

        try:
            yield fetch
        finally:
            if self._pending is future:
                self._pending = None
            if not future.done():
                future.set_exception(_ReadDiscarded())
                future.exception()

    async def __call__(self) -> ValueT:
        while True:
            with self.reserve() as fetch:
                future = self._pending
                assert future is not None
                if fetch is not None:
                    await fetch()
                try:
                    return await asyncio.shield(future)
                except _ReadDiscarded:
                    continue


class OperationExecution[ValueT, ProgressT](AsyncBinding[OperationStatus[ValueT, ProgressT]]):
    """One execution of an operation, shared by all callers that await it.

    The first waiter runs the loader in its own task. Later waiters join the
    same execution. Cancelling the loading task cancels the execution; cancelling
    a joining waiter leaves it running. Awaiting returns the value or raises the
    stored error, while status exposes progress and the final outcome.
    Resource loaders may await an execution: they track its outcome, without
    inheriting its input dependencies or repeating its work on reload.
    """

    def __init__(
        self,
        loader: Callable[[ProgressReporter[ProgressT]], Awaitable[ValueT]],
        *,
        context: OperationContext,
        initial: ProgressT,
        preparation: PreparedRead[Any] | None = None,
    ) -> None:
        self.preparation = preparation
        self._loader = loader
        self.context = context
        self._signal = Signal()
        self._status: OperationStatus[ValueT, ProgressT] = Pending(initial)
        self._completion: Completion[OperationStatus[ValueT, ProgressT]] = Completion()

    @override
    def __str__(self) -> str:
        return self.context.name

    @property
    def status(self) -> OperationStatus[ValueT, ProgressT]:
        """Return current progress or the terminal outcome and register observation."""
        _observe(self)
        self._signal.track()
        return self._status

    @property
    @override
    def pending(self) -> bool:
        """Whether the execution has not yet succeeded, failed, or been cancelled."""
        self._signal.track()
        return isinstance(self._status, Pending)

    @contextmanager
    def start_transaction(
        self, name: str, *, kind: TransactionPurpose = TransactionPurpose.SYSTEM
    ) -> Generator[TransactionContext]:
        """Start a fresh state-publishing transaction caused by this execution."""
        context = TransactionContext.create(
            name,
            kind=kind,
            cause=self.context.causal_ref(),
            root_transaction_id=self.context.root_transaction_id,
        )
        with fresh_transaction(transaction_context=context):
            yield context

    def __await__(self) -> Generator[Any, None, ValueT]:
        """Run or join this execution under the caller's owned task."""
        return self._awaited().__await__()

    @override
    async def resolve(self) -> OperationStatus[ValueT, ProgressT]:
        """Run or join this execution and return its status instead of unwrapping its value."""
        with settling(self):
            return await self._completion.run(self._execute, lambda: self._status)

    def _set_progress(self, value: ProgressT) -> None:
        match self._status:
            case Pending():
                self._status = Pending(value)
                self._signal.notify()
            case _:
                message = f"operation execution {self.context.execution_id} has already settled"
                raise RuntimeError(message)

    async def _awaited(self) -> ValueT:
        try:
            await self.resolve()
        finally:
            # Track the outcome, not the transient progress seen before awaiting.
            self._signal.track()
        match self._status:
            case Succeeded(value):
                return value
            case Failed(error):
                raise error
            case Cancelled():
                raise asyncio.CancelledError
            case Pending():
                message = f"operation {self.context.name!r} did not settle"
                raise RuntimeError(message)

    async def _execute(self) -> OperationStatus[ValueT, ProgressT]:
        progress = ProgressReporter(self)
        # An execution is a fixed request. Its inputs must not become dependencies
        # of a resource that happens to be the first caller awaiting it.
        consumer = FRAME.set(FRAME.get()._replace(collector=None))
        try:
            with causal_scope(self.context.causal_ref(), self.context.root_transaction_id):
                value = await self._loader(progress)
        except asyncio.CancelledError:
            current = self._status
            assert isinstance(current, Pending)
            self._status = Cancelled(current.progress)
            self._signal.notify()
            self._completion.cancel()
            self._emit("cancelled")
            raise
        except Exception as error:
            current = self._status
            assert isinstance(current, Pending)
            self._status = Failed(error, current.progress)
            self._signal.notify()
            self._emit("failed", error)
        else:
            self._status = Succeeded(value)
            self._signal.notify()
            self._emit("succeeded")
        finally:
            FRAME.reset(consumer)
        return self._status

    def _emit(self, status: str, error: BaseException | None = None) -> None:
        if not has_event_observers():
            return
        report = None if error is None else ExceptionReport.capture(error)
        emit_causal_event(
            OperationEventSnapshot(
                str(self.context.execution_id),
                None if self.context.root_transaction_id is None else str(self.context.root_transaction_id),
                self.context.cause,
                self.context.name,
                status,
                datetime.now(UTC),
                report,
            )
        )


class OperationDefinition[ValueT, ProgressT]:
    """A bound loader that creates a new execution on each call to start."""

    def __init__(
        self,
        loader: Callable[[ProgressReporter[ProgressT]], Awaitable[ValueT]],
        *,
        name: str,
        initial: ProgressT,
    ) -> None:
        self._loader = loader
        self.name = name
        self.initial = initial

    def start(
        self,
        *,
        caused_by: TransactionContext | OperationContext | None = None,
        cause: CausalRef | None = None,
        root_transaction_id: TransactionId | None = None,
        preparation: PreparedRead[Any] | None = None,
    ) -> OperationExecution[ValueT, ProgressT]:
        """Create an execution without starting its loader.

        Pass caused_by to link it to a transaction or another operation. Otherwise cause and
        root_transaction_id can identify an external origin. Await the execution or call
        resolve() to run it; multiple callers share that execution's outcome. If the
        loader uses a PreparedRead, pass it as preparation to allow speculative reads.
        """
        if caused_by is not None:
            if cause is not None or root_transaction_id is not None:
                message = "supply either caused_by or explicit cause and root identifiers"
                raise ValueError(message)
            cause = caused_by.causal_ref()
            root_transaction_id = caused_by.root_transaction_id
        context = OperationContext(uuid.uuid7(), cause, root_transaction_id, self.name)
        execution = OperationExecution(self._loader, context=context, initial=self.initial, preparation=preparation)
        execution._emit("started")
        return execution


def operation[OwnerT, ValueT, ProgressT](
    *, initial: ProgressT
) -> Callable[
    [Callable[[OwnerT, ProgressReporter[ProgressT]], Awaitable[ValueT]]],
    _OperationDescriptor[OwnerT, ValueT, ProgressT],
]:
    """Declare an asynchronous operation with an initial progress value.

    The decorated method receives a ProgressReporter. Accessing the attribute
    returns an OperationDefinition; call its start method for each execution.
    """

    def decorate(
        loader: Callable[[OwnerT, ProgressReporter[ProgressT]], Awaitable[ValueT]],
    ) -> _OperationDescriptor[OwnerT, ValueT, ProgressT]:
        return _OperationDescriptor(loader, initial=initial)

    return decorate


class _OperationDescriptor[OwnerT, ValueT, ProgressT]:
    """Bind one repeatable definition per owner instance."""

    def __init__(
        self,
        loader: Callable[[OwnerT, ProgressReporter[ProgressT]], Awaitable[ValueT]],
        *,
        initial: ProgressT,
    ) -> None:
        self.loader = loader
        self.initial = initial
        self.public_name = loader.__name__
        self._name = ""

    def __set_name__(self, owner: type, name: str) -> None:
        self.public_name = name
        self._name = f"__operation_definition_{name}"

    @overload
    def __get__(self, instance: None, owner: type | None = None) -> _OperationDescriptor[OwnerT, ValueT, ProgressT]: ...

    @overload
    def __get__(self, instance: OwnerT, owner: type | None = None) -> OperationDefinition[ValueT, ProgressT]: ...

    def __get__(
        self, instance: OwnerT | None, owner: type | None = None
    ) -> _OperationDescriptor[OwnerT, ValueT, ProgressT] | OperationDefinition[ValueT, ProgressT]:
        if instance is None:
            return self
        bound = instance.__dict__.get(self._name)
        if bound is None:
            bound = OperationDefinition(
                lambda progress: self.loader(instance, progress),
                name=f"{type(instance).__name__}.{self.public_name}",
                initial=self.initial,
            )
            instance.__dict__[self._name] = bound
        return bound


__all__ = [
    "Cancelled",
    "Failed",
    "OperationContext",
    "OperationDefinition",
    "OperationExecution",
    "OperationStatus",
    "Pending",
    "PreparedRead",
    "ProgressReporter",
    "Succeeded",
    "operation",
]
