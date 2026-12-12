"""Report the storage and cache state of a model's fields and computed values.

These reports are for tools such as debuggers and devtools panels. They describe
versions, identities, and dependencies without reading field values.
"""

from dataclasses import dataclass

from squid_reactivity._access import ReactiveStateOwner
from squid_reactivity._computed import _Computed
from squid_reactivity._model import _descriptors, _state_fields
from squid_reactivity._trace import Computation, Invalidation, ListenerDecision, Trace, trace

__all__ = [
    "CellReport",
    "Computation",
    "ComputedReport",
    "Invalidation",
    "ListenerDecision",
    "Trace",
    "inspect_cells",
    "inspect_computed",
    "trace",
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


@dataclass(frozen=True, slots=True)
class ComputedReport:
    """Describe a computation's cache in the current transaction/read-policy view."""

    identity: int
    evaluated: bool
    """Whether this view has a successfully evaluated result."""
    version: int
    sources: tuple[int, ...]
    """Identities of the cells and computeds its last run read, in read order."""


def inspect_cells(owner: ReactiveStateOwner) -> dict[str, CellReport]:
    """Report every declared state field on `owner`, by public name."""
    reports: dict[str, CellReport] = {}
    for name, descriptor in _state_fields(owner).items():
        cell = descriptor.cell(owner)
        reports[name] = CellReport(id(cell), cell.validated_version(), descriptor.is_set(owner), descriptor.opaque)
    return reports


def inspect_computed(owner: ReactiveStateOwner) -> dict[str, ComputedReport]:
    """Report every computed's cache in the current view without evaluating it."""
    reports: dict[str, ComputedReport] = {}
    for name, descriptor in _descriptors(type(owner), _Computed):
        node = descriptor.node(owner)
        cache = node.current_cache()
        reports[name] = ComputedReport(id(node), cache.settled, cache.version, tuple(map(id, cache.inputs.sources)))
    return reports
