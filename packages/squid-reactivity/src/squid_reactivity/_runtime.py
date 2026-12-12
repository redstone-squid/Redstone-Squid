"""Bookkeeping shared by tasks on one thread, independent of copied task contexts."""

import logging
import uuid
from collections import deque
from collections.abc import Callable, Generator
from contextlib import contextmanager
from threading import local

from squid_reactivity._access import _CURRENT_TRANSACTION, _READ_CONSISTENCY, _ReadConsistency
from squid_reactivity._tracking import FRAME

_log = logging.getLogger(__name__)

_MAX_RUNS = 100
"""How often one listener may run in a single pass before its changes count as a loop."""


class _ThreadState(local):
    def __init__(self) -> None:
        self.identity = uuid.uuid4()
        self.sequence = 0
        self.epoch = 0
        self.listeners: deque[Callable[[], None]] = deque()
        """Change listeners waiting to run, in the order they were first notified."""
        self.queued: set[Callable[[], None]] = set()
        """The members of `listeners`, for constant-time duplicate checks."""
        self.holds = 0
        """Open `hold()` blocks, plus one while the queue is running."""

    def bump_epoch(self) -> None:
        """Invalidate this thread's computed-cache fast path after a state change."""
        self.epoch += 1

    def schedule(self, run: Callable[[], None]) -> None:
        """Queue a listener, once, and run the queue now if nothing is being announced."""
        # Bound methods compare by (instance, function), so each listener queues once.
        if run not in self.queued:
            self.queued.add(run)
            self.listeners.append(run)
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
        runs: dict[Callable[[], None], int] = {}
        while self.listeners:
            run = self.listeners.popleft()
            # Forget it before running, so a change made by `run` can queue it again.
            self.queued.discard(run)
            runs[run] = runs.get(run, 0) + 1
            if runs[run] == _MAX_RUNS + 1:
                # Queued listeners are bound methods of effects and on_change() registrations.
                owner = getattr(run, "__self__", None)
                describe = getattr(owner, "describe", None)
                name = describe() if callable(describe) else repr(run)
                _log.error(
                    "%s ran %d times in response to one change and its remaining runs were skipped; "
                    "it, or another listener, keeps changing what it reads. It stays subscribed.",
                    name,
                    _MAX_RUNS,
                )
            if runs[run] <= _MAX_RUNS:
                run()


_runtime = _ThreadState()
