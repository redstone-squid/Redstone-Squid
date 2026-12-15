"""Coordinate reactive work shared by all tasks on one thread.

_ThreadState holds the epoch used by computed caches, the waits between
tasks joining asynchronous work, and the listener queue. A transaction
keeps its deferred listeners private until it closes. During publication
hold() lets subscribers queue listeners while delaying their execution
until notifications and result callbacks finish.
"""

import logging
import uuid
from collections import OrderedDict
from collections.abc import Generator
from contextlib import contextmanager
from threading import local
from typing import TYPE_CHECKING, Any

from squid_reactivity._access import _CURRENT_TRANSACTION, _READ_CONSISTENCY, _active, _ReadConsistency
from squid_reactivity._tracking import FRAME

if TYPE_CHECKING:
    from asyncio import Task

    from squid_reactivity.completion import Completion
    from squid_reactivity.subscriptions import _QueuedConsumer

_log = logging.getLogger(__name__)

_MAX_RUNS = 100
"""How often one listener may run in a single pass before its changes count as a loop."""


class _ThreadState(local):
    def __init__(self) -> None:
        self.identity = uuid.uuid4()
        self.sequence = 0
        self.epoch = 0
        self.waits: dict[Task[Any], Completion[Any]] = {}
        """One edge per task currently joining another task's reactive load."""
        self.listeners: OrderedDict[_QueuedConsumer, None] = OrderedDict()
        """Pending listeners in first notification order."""
        self.holds = 0
        """Open `hold()` blocks, plus one while the queue is running."""

    def bump_epoch(self) -> None:
        """Invalidate this thread's computed-cache fast path after a state change."""
        self.epoch += 1

    def schedule(self, listener: _QueuedConsumer) -> None:
        """Queue a listener once without moving it behind later arrivals."""
        # Another task can drain the thread queue while this transaction awaits.
        if (current := _active()) is not None:
            current.deferred_listeners[listener] = None
            return
        self.listeners[listener] = None
        self.deliver()

    @contextmanager
    def hold(self) -> Generator[None]:
        """Keep queued listeners waiting until this block exits. Blocks may nest."""
        self.holds += 1
        try:
            yield
        finally:
            self.holds -= 1
            self.deliver()

    def deliver(self) -> None:
        """Run queued listeners in the order they were first notified.

        A listener that changes state queues the listeners it affects behind those already
        waiting, so each one sees a cause before its consequences. Nothing runs while a
        hold() block is open or while the calling code has a transaction open; that
        transaction runs the queue when it finishes.

        The queue can start inside whatever code made the last change: a computed function
        initializing an object, or a task that inherited a finished transaction. Listeners
        do not belong to that code, so they run without its transaction, read policy,
        write restriction, or dependency capture.
        """
        if self.holds or not self.listeners:
            return
        current = _CURRENT_TRANSACTION.get()
        if current is not None and not current.closed:
            return
        # Held while running, so a commit made by a listener queues behind this pass
        # and does not start a nested one.
        self.holds += 1
        try:
            with (
                _CURRENT_TRANSACTION.set(None),
                _READ_CONSISTENCY.set(_ReadConsistency.DEFAULT),
                FRAME.get().delivering(),
            ):
                self._run_queue()
        finally:
            self.holds -= 1

    def _run_queue(self) -> None:
        runs: dict[_QueuedConsumer, int] = {}
        while self.listeners:
            # Remove it first so a change during delivery can queue it again.
            listener, _ = self.listeners.popitem(last=False)
            runs[listener] = runs.get(listener, 0) + 1
            if runs[listener] == _MAX_RUNS + 1:
                _log.error(
                    "%s ran %d times in response to one change and its remaining runs were skipped; "
                    "it, or another listener, keeps changing what it reads. It stays subscribed.",
                    listener.describe(),
                    _MAX_RUNS,
                )
            if runs[listener] <= _MAX_RUNS:
                listener._deliver()


_runtime = _ThreadState()
