"""Keep consumers subscribed to the state they read.

Effect and ChangeListener inherit delivery from _QueuedConsumer. Each
keeps the Dependencies from its last read and a Subscriptions object
listening at the addresses reachable through those inputs.

A notification queues the consumer in _runtime. On delivery it validates
its inputs and reruns if they changed. Even an equal computed result can
come from a different branch, so it refreshes subscriptions either way.

Consumers that choose their own delivery time can use Subscriptions directly.
"""

import logging
import weakref
from collections.abc import Callable, Sequence
from inspect import isawaitable, iscoroutine, iscoroutinefunction
from types import TracebackType
from typing import Self, override

from squid_reactivity._access import _CURRENT_TRANSACTION
from squid_reactivity._cells import CellAddress
from squid_reactivity._runtime import _runtime
from squid_reactivity._tracking import Dependencies, _equal, _recording, capture_reads, observe_reads
from squid_reactivity.topics import DependencyAddress, Topic
from squid_reactivity.transactions._context import continuation_callback

__all__ = ["ChangeListener", "Effect", "Subscriptions", "effect", "on_change"]

_log = logging.getLogger(__name__)

type _Detach = Callable[[], Callable[[], None] | None]
"""Silence one subscription and return any bus cleanup still required."""


def _listener_result[T](result: T, role: str, *, read: bool = False) -> T:
    """Reject unawaited work while allowing a reader to observe an existing future."""
    if result is None:
        return result
    if iscoroutine(result):
        result.close()
    elif read or not isawaitable(result):
        return result
    message = f"{role} must be synchronous"
    raise TypeError(message)


class Subscriptions:
    """Update a consumer's subscriptions without missing changes.

    stage() adds the new addresses while retaining the old ones. Once the
    consumer accepts the new result, commit() drops obsolete subscriptions.
    discard() instead restores the old set. Only one set may be staged at
    a time. close() releases everything. Unsubscribe failures are reported
    together after trying every removal.
    """

    def __init__(self, callback: Callable[[DependencyAddress], None]) -> None:
        self._callback: Callable[[DependencyAddress], None] | None = callback
        self._committed: tuple[DependencyAddress, ...] = ()
        self._staged: tuple[DependencyAddress, ...] | None = None
        self._registering = False
        self._subscriptions: dict[DependencyAddress, _Detach] = {}

    @property
    def committed(self) -> tuple[DependencyAddress, ...]:
        return self._committed

    @property
    def staged(self) -> tuple[DependencyAddress, ...] | None:
        return self._staged

    @property
    def subscribed_addresses(self) -> tuple[DependencyAddress, ...]:
        """Addresses with active subscriptions, including any staged additions."""
        return tuple(self._subscriptions)

    def stage(self, addresses: Sequence[DependencyAddress]) -> None:
        if self._callback is None:
            message = "cannot stage subscriptions after close"
            raise RuntimeError(message)
        if self._registering or self._staged is not None:
            message = "a subscription candidate is already staged"
            raise RuntimeError(message)
        wanted = tuple(dict.fromkeys(addresses))
        if any(not isinstance(address, (Topic, CellAddress)) for address in wanted):
            message = "subscriptions require a Topic or CellAddress; resolve topic names through a bus"
            raise TypeError(message)
        # A bus may deliver a notification synchronously during subscribe().
        # Reserve the candidate but don't allow it to commit until fully attached.
        self._registering = True
        self._staged = wanted
        try:
            for address in wanted:
                if address in self._subscriptions:
                    continue
                self._subscriptions[address] = (
                    self._subscribe_topic(address) if isinstance(address, Topic) else address.subscribe(self._callback)
                )
                if self.staged is None:
                    message = "subscriptions were cleared while staging"
                    raise RuntimeError(message)  # noqa: TRY301
        except BaseException:
            self._retain(self._committed)
            raise
        finally:
            self._registering = False

    def _subscribe_topic(self, address: Topic) -> _Detach:
        # A bus owns its callbacks strongly. Keep the same lifetime as a
        # cell subscription even if the caller drops the whole consumer.
        def expired(_reference: weakref.ReferenceType[Self]) -> None:
            try:
                unsubscribe()
            except Exception:
                _log.exception("failed to release abandoned topic subscription")

        owner: weakref.ReferenceType[Self] | None = weakref.ref(self, expired)

        def notify(topic: Topic) -> None:
            if owner is not None and (subscriptions := owner()) is not None and subscriptions._callback is not None:
                subscriptions._callback(topic)

        try:
            unsubscribe = address.subscribe(notify)
        except BaseException:
            owner = None
            raise

        def detach() -> Callable[[], None]:
            nonlocal owner
            # Silence a stale callback even if the bus fails to unregister it.
            owner = None
            return unsubscribe

        return detach

    def commit(self) -> None:
        self._retain(self._require_staged())

    def discard(self) -> None:
        """End the staged candidate without replacing the committed projection."""
        self._require_staged()
        self._retain(self._committed)

    def clear(self) -> None:
        """Release all subscriptions while allowing this consumer to subscribe again."""
        self._retain(())

    def close(self) -> None:
        """Release every committed or staged subscription and prevent reuse."""
        if self._callback is None:
            return
        self._callback = None
        self.clear()

    def _require_staged(self) -> tuple[DependencyAddress, ...]:
        if self._registering or self._staged is None:
            message = "no subscription candidate is staged"
            raise RuntimeError(message)
        return self._staged

    def _retain(self, addresses: tuple[DependencyAddress, ...]) -> None:
        self._committed = addresses
        self._staged = None
        wanted = set(addresses)
        # A bus may publish synchronously during unsubscribe. Remove cell
        # callbacks and silence every obsolete topic before calling any bus.
        cleanup: list[Callable[[], None]] = []
        for key in tuple(self._subscriptions):
            if key in wanted:
                continue
            detach = self._subscriptions.pop(key)
            if (release := detach()) is not None:
                cleanup.append(release)
        errors: list[Exception] = []
        for unsubscribe in cleanup:
            try:
                unsubscribe()
            except Exception as error:
                errors.append(error)
        if errors:
            message = "failed to release subscriptions"
            raise ExceptionGroup(message, errors)


class _QueuedConsumer:
    """Schedule a listener when any of its subscribed addresses publishes a change."""

    def __init__(self, role: str, function: Callable[..., object]) -> None:
        name = getattr(function, "__qualname__", None) or type(function).__qualname__
        self._description = f"{role} {name}"
        if iscoroutinefunction(function):
            message = f"{self._description} must be synchronous"
            raise TypeError(message)
        self._closed = False
        self._dependencies: Dependencies | None = None
        # A bound method would keep an abandoned consumer alive until cyclic GC.
        owner = weakref.ref(self)

        def notified(_address: DependencyAddress) -> None:
            if (consumer := owner()) is not None:
                _runtime.schedule(consumer)

        self._subscriptions = Subscriptions(notified)

    def close(self) -> None:
        """Stop listening. Closing twice is harmless."""
        self._closed = True
        self._dependencies = None
        self._subscriptions.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None, traceback: TracebackType | None
    ) -> None:
        self.close()

    def _subscribe(self, dependencies: Dependencies) -> None:
        if self._closed:
            return
        # A listener created inside a transaction read the committed computed
        # caches. Follow those same inputs, then register in the caller's scope.
        with _CURRENT_TRANSACTION.set(None):
            addresses = dependencies.addresses()
        if addresses != self._subscriptions.committed:
            self._subscriptions.stage(addresses)
            try:
                self._subscriptions.commit()
            except ExceptionGroup:
                # The new set is already active. A failed removal can't undo it.
                _log.exception("%s failed to release obsolete subscriptions", self.describe())
        if not self._closed:
            self._dependencies = dependencies

    def _deliver(self) -> None:
        if self._closed:
            return
        try:
            previous = self._dependencies
            try:
                current = previous is not None and previous.current()
            except Exception:
                # The reader may handle a failed computed with a fallback.
                # Let the normal run follow the inputs of whichever branch it takes.
                current = False
            if self._closed:
                return
            if recording := _recording():
                recording._listener(self, previous, run=not current)
            if current and previous is not None:
                # Validation can switch a computed to new inputs without changing its value.
                self._subscribe(previous)
            else:
                self._rerun()
        except Exception:
            _log.exception("%s failed", self.describe())

    def _rerun(self) -> None:
        raise NotImplementedError

    def describe(self) -> str:
        """Keep the diagnostic name available even after a callback closes its listener."""
        return self._description


class ChangeListener[ValueT](_QueuedConsumer):
    """Compare each read with the last successful value before calling back."""

    def __init__(self, read: Callable[[], ValueT], callback: Callable[[ValueT], None]) -> None:
        super().__init__("on_change callback", callback)
        self._callbacks: tuple[Callable[[], ValueT], Callable[[ValueT], None]] | None = (read, callback)
        # Committed state, also when created inside a transaction that may yet roll back.
        with _CURRENT_TRANSACTION.set(None), observe_reads() as dependencies:
            self._value: ValueT | None = _listener_result(read(), "on_change read", read=True)
        with _runtime.hold():
            self._subscribe(dependencies)

    @override
    def close(self) -> None:
        try:
            super().close()
        finally:
            self._callbacks = None
            self._value = None

    @override
    def _rerun(self) -> None:
        if self._callbacks is None:
            return
        read, callback = self._callbacks
        with observe_reads() as dependencies:
            try:
                value = _listener_result(read(), "on_change read", read=True)
            except Exception:
                # Follow the failed branch, keeping the last successful value for comparison.
                if dependencies.sources:
                    self._subscribe(dependencies)
                raise
        if self._closed:
            return
        self._subscribe(dependencies)
        if _equal(self._value, value) or self._closed:
            return
        self._value = value
        with continuation_callback():
            _listener_result(callback(value), "on_change callback")


class Effect(_QueuedConsumer):
    """Run a function with cleanup between runs and on close."""

    def __init__(self, run: Callable[[], Callable[[], None] | None]) -> None:
        super().__init__("effect", run)
        self._run: Callable[[], Callable[[], None] | None] | None = run
        self._cleanup: Callable[[], None] | None = None
        _runtime.schedule(self)

    @override
    def close(self) -> None:
        """Stop the effect and run the cleanup its last run returned, if any."""
        try:
            super().close()
        finally:
            self._run = None
            self._clean_up()

    @override
    def _rerun(self) -> None:
        self._clean_up()
        if self._run is None:
            return
        with capture_reads() as dependencies:
            try:
                cleanup = _listener_result(self._run(), "effect")
                if cleanup is not None and not callable(cleanup):
                    # Most often a function that returns a value, which on_change() is for.
                    message = f"an effect returns a cleanup function or None, not {type(cleanup).__name__}"
                    raise TypeError(message)  # noqa: TRY301
                self._cleanup = cleanup
            except Exception:
                # What the run read before failing is still subscribed, so a change retries.
                _log.exception("an effect failed")
        if self._closed:
            # close() ran before the body returned its cleanup.
            self._clean_up()
            return
        # A run that assigned something it had already read is out of date as it ends. Its
        # first run was not subscribed yet to hear that, so check instead of relying on it.
        try:
            current = dependencies.current()
        finally:
            self._subscribe(dependencies)
        if not current:
            _runtime.schedule(self)

    def _clean_up(self) -> None:
        cleanup, self._cleanup = self._cleanup, None
        if cleanup is not None:
            try:
                _listener_result(cleanup(), "effect cleanup")
            except Exception:
                _log.exception("an effect cleanup failed")


def on_change[ValueT](read: Callable[[], ValueT], callback: Callable[[ValueT], None]) -> ChangeListener[ValueT]:
    """Call `callback` with the new value whenever the result of `read` changes.

    The read-only function `read` establishes the initial value without
    calling `callback`. It runs again when its inputs change. Both functions
    are synchronous and see committed state. A commit triggers at most one
    callback after subscriber notifications and result hooks. Rollback triggers none.

    Keep the handle with ``listener = on_change(lambda: cart.total, update_badge)``.
    Swapping two items of the same price leaves the listener silent.

    To write, `callback` must open its own transaction. Affected listeners
    join the queue behind those already waiting. The queue allows 100 runs
    per listener per pass and logs any further attempts as a loop. The
    listener stays subscribed. Errors during delivery are logged.

    Returns:
        The listener. Models hold it weakly, so keep a reference and close
        it to stop the calls.
    """
    return ChangeListener(read, callback)


def effect(run: Callable[[], Callable[[], None] | None]) -> Effect:
    """Run `run` now and again when a value it read changes.

    Each run tracks its reads and may return a cleanup function to call before
    the next run and on close. Both must be synchronous. Use on_change() to
    act on a return value.

    Effects and on_change() listeners share a queue in notification order.
    If created or triggered inside a transaction, an effect waits for it to
    finish, including subscriber notifications and result callbacks.

    An effect can write directly or group assignments in a transaction.
    Writing a value it reads can queue it again. The queue allows 100 runs
    per effect per pass, then skips further attempts and logs the loop.
    If a run raises, the effect logs the error and keeps watching what it read.

    For example, this keeps a stored total in step with two fields::

        def update_total() -> None:
            cart.total = cart.apples + cart.pears


        totals = effect(update_total)

    Returns:
        The effect. Models hold it weakly, so keep a reference and close
        it to stop updates.
    """
    return Effect(run)
