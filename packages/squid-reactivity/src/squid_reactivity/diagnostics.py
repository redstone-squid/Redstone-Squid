"""Inspect a model's current state and follow reactive work over time.

inspect_model() reads cells and computed caches without evaluating them.
ModelSnapshot maps their identities back to field names.

record() combines two streams in one Recording. transactions._events
delivers redacted snapshots of transaction outcomes and async work.
Only the innermost recording also receives invalidations, computations
and listener decisions directly from the dependency graph.
"""

from collections.abc import Generator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from types import MappingProxyType
from typing import Literal

from squid_reactivity._access import ReactiveStateOwner
from squid_reactivity._computed import _Computed, _ComputedInput, _ComputedNode
from squid_reactivity._model import _descriptors, _state_fields
from squid_reactivity._tracking import _RECORDINGS, Dependencies, _ReactiveSource, _RecordingScope
from squid_reactivity.subscriptions import _QueuedConsumer
from squid_reactivity.transactions._events import (
    EventLedger,
    EventSink,
    copy_event_observers,
    emit_causal_event,
    emit_continuation_failure,
    has_event_observers,
    observe_events,
)
from squid_reactivity.transactions._snapshots import (
    DEFAULT_REDACTION,
    CausalEventSnapshot,
    ContinuationFailureSnapshot,
    OperationEventSnapshot,
    PreconditionSnapshot,
    RedactionPolicy,
    ResourceEventSnapshot,
    TransactionResultSnapshot,
    Validation,
)

__all__ = [
    "DEFAULT_REDACTION",
    "CausalEventSnapshot",
    "CellReport",
    "Computation",
    "ComputedReport",
    "ContinuationFailureSnapshot",
    "DiagnosticEvent",
    "EventLedger",
    "EventSink",
    "Invalidation",
    "ListenerDecision",
    "ModelSnapshot",
    "OperationEventSnapshot",
    "PreconditionSnapshot",
    "Recording",
    "RedactionPolicy",
    "ResourceEventSnapshot",
    "TransactionResultSnapshot",
    "Validation",
    "copy_event_observers",
    "emit_causal_event",
    "emit_continuation_failure",
    "has_event_observers",
    "inspect_model",
    "observe_events",
    "record",
]


@dataclass(frozen=True, slots=True)
class CellReport:
    """Describe the storage and assignment status of one declared field."""

    identity: int
    """`id()` of the cell, so a computed's sources can be resolved back to a name."""
    version: int
    assigned: bool
    """Whether the field holds a value of its own rather than its declared default."""
    opaque: bool
    target_id: str
    """Stable slot identifier used in transaction validation and history."""


@dataclass(frozen=True, slots=True)
class ComputedReport:
    """Describe a computation's cache in the current transaction/read-policy view."""

    identity: int
    evaluated: bool
    """Whether this view has a successfully evaluated result."""
    version: int
    sources: tuple[int, ...]
    """Identities of the cells and computeds its last run read, in read order."""


@dataclass(frozen=True, slots=True)
class ModelSnapshot:
    """Declared fields and cached computations in the current transaction and read policy."""

    cells: Mapping[str, CellReport]
    computed: Mapping[str, ComputedReport]

    @property
    def names(self) -> dict[int, str]:
        """Resolve local identities in dependency graphs and recordings."""
        return {node.identity: key for fields in (self.cells, self.computed) for key, node in fields.items()}

    def inputs(self, name: str) -> tuple[str, ...]:
        """Resolve a computed's direct inputs to local names in read order."""
        names = self.names
        return tuple(names.get(source, "<external>") for source in self.computed[name].sources)

    def checks(self, result: TransactionResultSnapshot) -> dict[str, PreconditionSnapshot]:
        """Find the version checks on this model in a recorded transaction."""
        if result.validation is None:
            return {}
        names = {cell.target_id: name for name, cell in self.cells.items()}
        return {names[check.target_id]: check for check in result.validation.preconditions if check.target_id in names}


def inspect_model(owner: ReactiveStateOwner) -> ModelSnapshot:
    """Inspect one model without evaluating computed properties or retaining the owner."""
    cells: dict[str, CellReport] = {}
    for name, descriptor in _state_fields(owner).items():
        cell = descriptor.cell(owner)
        cells[name] = CellReport(
            id(cell), int(cell.validated_version()), descriptor.is_set(owner), descriptor.opaque, cell.target_id
        )
    computed: dict[str, ComputedReport] = {}
    for name, descriptor in _descriptors(type(owner), _Computed).items():
        node = descriptor.node(owner)
        cache = node.current_cache()
        computed[name] = ComputedReport(id(node), cache.settled, cache.version, tuple(map(id, cache.inputs.sources)))
    return ModelSnapshot(MappingProxyType(cells), MappingProxyType(computed))


type _Outcome = Literal["hit", "changed", "equal", "failed", "pending"]


@dataclass(frozen=True, slots=True)
class Invalidation:
    """The first changed input found while validating a cached result."""

    identity: int
    name: str
    source_id: int
    source_name: str
    expected_version: int
    actual_version: int


@dataclass(frozen=True, slots=True)
class Computation:
    """One synchronous computed access, with body time when evaluated."""

    identity: int
    name: str
    outcome: _Outcome
    duration_ns: int | None = None


@dataclass(frozen=True, slots=True)
class ListenerDecision:
    """Whether a queued listener should run after validating its last observation."""

    identity: int
    name: str
    observation_id: int | None
    run: bool


type DiagnosticEvent = CausalEventSnapshot | Invalidation | Computation | ListenerDecision


class Recording(EventLedger[DiagnosticEvent]):
    """One bounded timeline of transactions, asynchronous work and local dependency decisions."""

    def _invalidate(self, target: object, name: str, source: _ReactiveSource, expected: int, actual: int) -> None:
        if isinstance(source, _ComputedInput):
            source = source.node
        address = source.address
        label = address._trace_label if address is not None else getattr(source, "_label", type(source).__name__)
        self.accept(Invalidation(id(target), name, id(source), label, expected, actual))

    def _computation(self, node: _ComputedNode, outcome: _Outcome, duration_ns: int | None = None) -> None:
        self.accept(Computation(id(node), node._label, outcome, duration_ns))

    def _listener(self, listener: _QueuedConsumer, previous: Dependencies | None, *, run: bool) -> None:
        observation = id(previous) if previous is not None else None
        self.accept(ListenerDecision(id(listener), listener.describe(), observation, run))


@contextmanager
def record(
    *, limit: int = 100, redaction: RedactionPolicy = DEFAULT_REDACTION, include_validation: bool = True
) -> Generator[Recording]:
    """Record reactive work and dependency decisions in delivery order.

    Nested recordings each observe transaction and asynchronous events. Only the
    innermost active recording traces computations and listener decisions.
    """
    recording = Recording(limit)
    scope = _RecordingScope(recording)
    # A child task can outlive the inner scope while the outer one is still recording.
    parents = (parent for parent in _RECORDINGS.get() if parent.current is not None)
    with (
        observe_events(recording, redaction=redaction, include_validation=include_validation),
        _RECORDINGS.set((scope, *parents)),
    ):
        try:
            yield recording
        finally:
            scope.current = None
