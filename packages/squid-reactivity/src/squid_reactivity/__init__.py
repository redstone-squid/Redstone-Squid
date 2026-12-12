"""Track dependencies between model fields and publish related changes together.

Declare fields with state() and derived values with @computed on a Reactive model.
Reads record dependencies; assignments advance versions and notify subscribers.
A transaction stages related writes and publishes them when its block succeeds.
Resources cache asynchronous loads; operations expose explicitly started work
and its progress.

Models and their consumers belong to one thread. Independent threads may use
separate reactive objects when started with separate execution contexts.
"""

from squid_reactivity._cells import Signal
from squid_reactivity._computed import computed
from squid_reactivity._errors import (
    ReactiveConflictError,
    ReactiveCycleError,
    ReactiveWriteError,
    ReactivityError,
)
from squid_reactivity._model import Reactive, export_state, restore_state, state
from squid_reactivity._tracking import Dependencies, addresses, capture_reads, observe_reads, untracked
from squid_reactivity.subscriptions import effect, on_change
from squid_reactivity.transactions import current_transaction, transaction

__all__ = [
    "Dependencies",
    "Reactive",
    "ReactiveConflictError",
    "ReactiveCycleError",
    "ReactiveWriteError",
    "ReactivityError",
    "Signal",
    "addresses",
    "capture_reads",
    "computed",
    "current_transaction",
    "effect",
    "export_state",
    "observe_reads",
    "on_change",
    "restore_state",
    "state",
    "transaction",
    "untracked",
]
