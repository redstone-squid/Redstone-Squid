"""Restore shared view state on load and save snapshots after reactive commits.

PersistentStatePool retains one model per scope. The first load creates an
instance, restores its saved fields, and only then makes it available to other
consumers. Later commits that change a persistent field queue snapshots for a
worker, so storage latency does not hold up the reactive action.
"""

import asyncio
import logging
from collections import OrderedDict
from collections.abc import AsyncGenerator, Callable, Hashable, Mapping
from contextlib import AsyncExitStack, asynccontextmanager
from functools import partial
from types import MappingProxyType
from weakref import WeakValueDictionary

import anyio
from anyio.abc import TaskStatus

from squid_reactivity import Reactive, export_state, on_change, restore_state
from squid_reactivity.subscriptions import ChangeListener
from squid_reactivity.transactions import TransactionContext, current_origin, fresh_transaction
from squid_storage.scoped import ScopedStore, Slot

_logger = logging.getLogger(__name__)


class PersistentStatePool[ScopeT: Hashable, SharedT: Reactive]:
    """Hydrate one reactive model per scope and persist its committed state.

    Start run in a host-owned task group before the first load. Different scopes
    hydrate concurrently. The factory must create a new model on every call.
    Scopes compare by Python equality. Callers loading the same scope share
    one restored model until it is retired.

    Commits queue the latest snapshot per scope. The worker serves scopes in
    arrival order. Failed writes go to on_error or the log without a retry or
    rollback. Read errors propagate to the caller. Close drains the queue and
    permanently stops accepting loads and new writes.
    """

    def __init__(
        self,
        factory: Callable[[ScopeT], SharedT],
        *,
        store: ScopedStore,
        slot: Slot[ScopeT, Mapping[str, object]],
        on_error: Callable[[BaseException], None] | None = None,
    ) -> None:
        self.store = store
        self.slot = slot
        self._factory = factory
        self._models: dict[ScopeT, SharedT] = {}
        self._on_error = on_error
        self._listeners: dict[ScopeT, ChangeListener[dict[str, object]]] = {}
        self._pending: OrderedDict[ScopeT, Mapping[str, object]] = OrderedDict()
        self._scope_locks: WeakValueDictionary[ScopeT, asyncio.Lock] = WeakValueDictionary()
        self._clear_lock = asyncio.Lock()
        self._pending_event = asyncio.Event()
        self._writing: dict[ScopeT, asyncio.Event] = {}
        self._running = False
        self._closing = False

    async def run(self, *, task_status: TaskStatus[None] = anyio.TASK_STATUS_IGNORED) -> None:
        """Own the persistence worker until close drains it or the caller cancels.

        Use await tasks.start(pool.run) to wait until loading can begin. This coroutine
        drains pending snapshots. After cancellation, a later run resumes with the newest
        snapshot for each scope.
        """
        if self._running:
            msg = "persisted pool is already running"
            raise RuntimeError(msg)
        if self._closing:
            msg = "persisted pool is closed"
            raise RuntimeError(msg)
        self._running = True
        try:
            task_status.started()
            while True:
                # A cancelled worker may have consumed the wakeup while
                # waiting for a concurrent retire to finish writing.
                if not self._pending:
                    await self._pending_event.wait()
                self._pending_event.clear()
                await self.flush()
                if self._closing:
                    return
        finally:
            self._running = False

    @asynccontextmanager
    async def _lock_scope(self, scope: ScopeT) -> AsyncGenerator[None]:
        # Only admission needs the global lock. The holder and its waiters keep
        # the scope lock alive until the last operation on that scope finishes.
        async with self._clear_lock:
            lock = self._scope_locks.get(scope)
            if lock is None:
                lock = self._scope_locks[scope] = asyncio.Lock()
        async with lock:
            yield

    async def load(self, scope: ScopeT) -> SharedT:
        """Return the canonical model, hydrating it before the first caller can edit it.

        Load new scopes before staging other changes in a transaction. Hydration
        commits independently so rolling back the caller preserves the saved state.
        """
        async with self._lock_scope(scope):
            if self._closing:
                msg = "persisted pool is closed"
                raise RuntimeError(msg)
            existing = self._models.get(scope)
            if existing is not None:
                return existing
            if not self._running:
                msg = "persisted pool is not running; start run() before loading a model"
                raise RuntimeError(msg)

            # A transaction publishes writes to objects born inside it immediately.
            # Constructing the model in the caller's transaction would also exempt
            # that caller's later edits from rollback.
            context = TransactionContext.create("storage.load", origin=current_origin())
            with fresh_transaction(transaction_context=context) as hydration:
                created = self._factory(scope)
                if not isinstance(created, Reactive):
                    msg = "reactive factory must return a Reactive object"
                    raise TypeError(msg)
                if not hydration.created(created):
                    msg = "reactive factory must construct a new model on each call"
                    raise ValueError(msg)
                values = await self.store.get(self.slot, scope)
                if self._closing or not self._running:
                    msg = "persisted pool stopped while loading a model"
                    raise RuntimeError(msg)
                if values is not None:
                    restore_state(created, values)

            # Listen only after hydration so restoring the saved fields queues no write.
            self._listeners[scope] = on_change(lambda: export_state(created), partial(self._stage, scope))
            self._models[scope] = created
            return created

    def get_existing(self, scope: ScopeT) -> SharedT | None:
        """Return the model already loaded for scope, or None. Reads nothing."""
        return self._models.get(scope)

    def active(self) -> Mapping[ScopeT, SharedT]:
        """Snapshot the loaded models. Inspection only, so it stays synchronous."""
        return MappingProxyType(dict(self._models))

    async def retire(self, scope: ScopeT) -> SharedT | None:
        """Detach a cached handle without deleting its stored data.

        Wait only for this scope's writes to finish. A later load restores the
        stored value into a new handle. The retired handle remains reactive, but its future
        commits cannot overwrite the new handle's slot. Return None if the scope was not loaded.
        """
        async with self._lock_scope(scope):
            retired = self._models.get(scope)
            if retired is None:
                return None
            # Finish the old generation's writes before making its scope available
            # for hydration. Cancellation leaves the existing handle attached.
            while scope in self._pending or scope in self._writing:
                await self._write_scope(scope)
            self._detach(scope)
            return retired

    async def clear(self) -> None:
        """Retire every cached handle, preserving the stored values."""
        async with self._clear_lock, AsyncExitStack() as locks:
            for lock in tuple(self._scope_locks.values()):
                await locks.enter_async_context(lock)
            await self.flush()
            for scope in tuple(self._models):
                self._detach(scope)

    async def flush(self) -> None:
        """Write pending snapshots, including updates staged during a write.

        A cancelled write stays queued unless a newer snapshot superseded it.
        An explicit flush also drains a stopped pool.
        """
        while self._pending or self._writing:
            await self._write_scope(next(iter(self._pending or self._writing)))

    async def _write_scope(self, scope: ScopeT) -> None:
        # A concurrent retire or flush can drain another scope while this one
        # waits for storage. Never let a newer snapshot overtake its predecessor.
        if (writing := self._writing.get(scope)) is not None:
            await writing.wait()
            return
        values = self._pending.pop(scope)
        self._writing[scope] = asyncio.Event()
        try:
            await self.store.put(self.slot, scope, values)
        except anyio.get_cancelled_exc_class():
            self._pending.setdefault(scope, values)
            self._pending_event.set()
            raise
        except Exception as error:
            self._report(error)
        finally:
            self._writing.pop(scope).set()

    async def close(self) -> None:
        """Drain pending writes, reject new loads and let run return.

        The pool retains loaded models and their listeners to report writes after
        close. Await clear() to release them and stop reporting dropped writes.
        """
        self._closing = True
        self._pending_event.set()
        await self.flush()

    def _detach(self, scope: ScopeT) -> None:
        self._listeners.pop(scope).close()
        del self._models[scope]

    def _stage(self, scope: ScopeT, values: Mapping[str, object]) -> None:
        if self._closing:
            # Queuing here would drop the write silently: no worker is left to drain it.
            # A namespace outliving its pool is the host's mistake, so it is reported like
            # any other persistence failure rather than raised into the action.
            self._report(RuntimeError(f"persisted pool is closed; dropped a write for scope {scope!r}"))
            return
        self._pending[scope] = values
        self._pending_event.set()

    def _report(self, error: BaseException) -> None:
        if self._on_error is None:
            _logger.error("persisted shared-state write failed", exc_info=(type(error), error, error.__traceback__))
            return
        try:
            self._on_error(error)
        except BaseException:
            _logger.exception("persisted shared-state error hook failed")


__all__ = ["PersistentStatePool"]
