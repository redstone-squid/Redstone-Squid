"""Track dependencies between model fields and publish related changes together.

Follow one effect through a change of inputs.

    class Cart(Reactive):
        apples: int = state(0)
        pears: int = state(0)
        detailed: bool = state(False)

        @computed
        def selected(self) -> int:
            return self.pears if self.detailed else self.apples

    cart = Cart()
    with effect(lambda: print(cart.selected)):  # Prints 0.
        with transaction():
            cart.detailed = True               # Switches to pears, still 0.
        cart.apples = 1                        # Nobody is listening to apples now.
        cart.pears = 2                         # Prints 2.

Each reader records its direct inputs in Dependencies (_tracking).

    effect                -> selected                 -> detailed, apples
    subscriptions.Effect     _computed._ComputedNode     _cells._Cell

Each state() descriptor in _model gives its cell a notification address.
The computed property has none, so the effect subscribes to both cells.

The transaction stages the write to detailed. Commit publishes it and
notifies subscribers. The thread's listener queue (_runtime) waits until
the result callbacks finish before asking the effect to check its inputs.

Validation recomputes selected. Its value is still 0, so the effect skips
printing but refreshes its subscriptions to follow detailed and pears.

Resources also track their loaders' inputs. Operations expose progress and
outcomes through a Signal. Topics let external changes enter the same graph.
Each thread owns its models and consumers and needs a fresh execution context.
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
