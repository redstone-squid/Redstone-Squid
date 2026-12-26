"""Store field values and connect readers to their notification addresses.

_Cell.read() checks the active transaction for a staged value. A committed
read can also establish a version check for commit. Independently, the
evaluation frame records the version the reader saw for cache validation.

CellAddress pairs an owner and field name so Subscriptions can listen for
publication. VersionSource uses a cell for transaction checks on external
state. Signals and topics use _Version for immediate changes.
"""

import logging
import uuid
import weakref
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum, auto
from typing import TYPE_CHECKING, Final, override

from squid_reactivity._access import _READ_CONSISTENCY, SubscriptionSource, _active, _ReadConsistency
from squid_reactivity._runtime import _runtime
from squid_reactivity._tracking import FRAME, _ReactiveSource, _Revision, _WriteVersion

if TYPE_CHECKING:
    from squid_reactivity.topics import DependencyAddress


_logger = logging.getLogger(__name__)


type SubscriberRegistry = dict[str, dict[weakref.ReferenceType[_Subscription], None]]


@dataclass(frozen=True, slots=True, eq=False)
class CellAddress:
    """Identify a reactive field by owner identity and field name."""

    owner: SubscriptionSource
    name: str

    @override
    def __eq__(self, other: object) -> bool:
        if not isinstance(other, CellAddress):
            return NotImplemented
        return other.owner is self.owner and other.name == self.name

    @override
    def __hash__(self) -> int:
        return hash((id(self.owner), self.name))

    @override
    def __str__(self) -> str:
        """Return a diagnostic name such as ``Preferences(7).theme``."""
        return f"{self.owner!r}.{self.name}"

    @property
    def _trace_label(self) -> str:
        return f"{type(self.owner).__name__}.{self.name}"

    def subscribe(self, callback: Callable[[CellAddress], None]) -> Callable[[], None]:
        """Subscribe until the returned callable is called or released.

        The owner holds the subscription weakly: it ends when the returned callable is
        garbage collected, even if it was never called.
        """
        subscribers = self.owner._reactive_subscribers
        name = self.name
        subscription = _Subscription(callback)

        def remove(reference: weakref.ReferenceType[_Subscription]) -> None:
            entries = subscribers.get(name)
            if entries is None:
                return
            entries.pop(reference, None)
            if not entries:
                del subscribers[name]

        # A dormant field may never publish again. Remove expired entries
        # immediately while keeping live subscribers in registration order.
        reference = weakref.ref(subscription, remove)
        registered = subscribers.setdefault(name, {})
        registered[reference] = None
        # GC can expire the last other entry between those two lines, detaching the set.
        if len(registered) == 1 and (current := subscribers.setdefault(name, registered)) is not registered:
            current[reference] = None

        def unsubscribe() -> None:
            subscription.callback = None
            remove(reference)

        return unsubscribe

    def publish(self) -> None:
        """Notify current subscribers, skipping any removed before their turn."""
        for reference in tuple(self.owner._reactive_subscribers.get(self.name, ())):
            subscription = reference()
            if subscription is not None and subscription.callback is not None:
                try:
                    subscription.callback(self)
                except Exception:
                    _logger.exception("reactive subscriber failed for %s", self._trace_label)


@dataclass(eq=False, slots=True, weakref_slot=True)
class _Subscription:
    callback: Callable[[CellAddress], None] | None


class _Missing(Enum):
    VALUE = auto()


_MISSING: Final = _Missing.VALUE
"""No value: an unassigned cell or an unstaged replacement. Distinct from None, which is a real value."""


class _Cell[ValueT](_ReactiveSource):
    """Store one field's value, version and optional notification address.

    _MISSING distinguishes an unassigned cell from a field set to None.
    VersionSource leaves its cell unassigned and uses only its version.
    """

    __slots__ = ("__weakref__", "_address", "identity", "reversible", "revision", "value")

    def __init__(
        self, value: ValueT | _Missing = _MISSING, version: int = 0, address: DependencyAddress | None = None
    ) -> None:
        self.identity = uuid.uuid7()
        self.value: ValueT | _Missing = value
        self.revision: _Revision = version
        self.reversible = True
        self._address = address

    @property
    @override
    def address(self) -> DependencyAddress | None:
        return self._address

    @property
    def version(self) -> int:
        """Committed number for conflict checks and patch history."""
        return int(self.revision)

    @property
    def target_id(self) -> str:
        """Stable slot identifier shared by validation, inspection and undo."""
        return f"slot:{self.identity}"

    @property
    def label(self) -> str:
        """Name the field without formatting its owner or the values it holds."""
        return self.target_id if self.address is None else self.address._trace_label

    def read(self) -> ValueT | _Missing:
        """Return the value this reader should see, staged write included, and record it."""
        current = _active()
        if current is not None:
            entry = current.staged(self)
            if entry is not None:
                # A staged read does not observe committed state, so it adds no
                # commit-time version precondition.
                self.track(entry.version)
                return entry.value
            policy = _READ_CONSISTENCY.get()
            if self.address is not None and policy is not _ReadConsistency.RELAXED:
                current.observe(self, strong=policy is _ReadConsistency.STRONG)
        self.track(self.revision)
        return self.value

    def peek(self) -> ValueT | _Missing:
        """Return what read() would, without recording it. _MISSING may itself be the staged value."""
        current = _active()
        entry = None if current is None else current.staged(self)
        return self.value if entry is None else entry.value

    def write(self, value: ValueT | _Missing) -> None:
        self.value = value
        self.touch()

    def touch(self) -> None:
        """Advance the version without replacing the value."""
        self.revision = self.version + 1
        _runtime.bump_epoch()

    def track(self, version: _Revision) -> None:
        """Record a read of this cell at `version` with whatever is consuming it."""
        FRAME.get().record(self, version)

    @override
    def dependencies(self) -> tuple[_ReactiveSource, ...]:
        return ()

    @override
    def validated_version(self) -> _Revision:
        """Return the staged version when present, otherwise the committed version."""
        current = _active()
        if current is not None:
            entry = current.staged(self)
            if entry is not None:
                return entry.version
        return self.revision


class _SourceCell(_Cell[None]):
    """Version of state held elsewhere, which a transaction can stage without staging a value."""

    __slots__ = ()

    @override
    def track(self, version: _Revision) -> None:
        super().track(self.validated_version())

    @override
    def validated_version(self) -> _Revision:
        current = _active()
        staged = None if current is None else current.source_versions.get(self)
        return self.revision if staged is None else staged


class VersionSource(SubscriptionSource):
    """Base for transaction participants that store their own state.

    Call _track_version() on reads, _stage_version() after staging a change,
    _advance_version() when applying it, and _publish_version() during finalization. Readers subscribe to the owner's
    "version" address. Strong reads require that version to hold through commit.
    """

    __slots__ = ("_reactive_subscribers", "_version_cell")

    def __init__(self) -> None:
        self._reactive_subscribers: SubscriberRegistry = {}
        self._version_cell = _SourceCell(address=CellAddress(self, "version"))

    def _track_version(self) -> None:
        self._version_cell.read()

    def _stage_version(self) -> None:
        """Make readers in this transaction look again, leaving other readers undisturbed."""
        current = _active()
        assert current is not None
        number = int(self._version_cell.validated_version()) + 1
        current.source_versions[self._version_cell] = _WriteVersion(number)
        _runtime.bump_epoch()

    def _advance_version(self) -> None:
        self._version_cell.touch()

    def _publish_version(self) -> None:
        CellAddress(self, "version").publish()

    def _clear_version_subscribers(self) -> None:
        # A publication already in progress holds a snapshot of the weak references.
        registrations = tuple(self._reactive_subscribers.values())
        self._reactive_subscribers.clear()
        for entries in registrations:
            for reference in entries:
                if (subscription := reference()) is not None:
                    subscription.callback = None


class _Version(_ReactiveSource):
    """Track immediate changes without adding a transaction precondition.

    Signals and topics supply their own addresses and notify subscribers
    after advancing. A transaction's rollback cannot undo an advance.
    """

    __slots__ = ("_revision",)

    def __init__(self) -> None:
        self._revision = 0

    @property
    def version(self) -> int:
        return self._revision

    def _track(self) -> None:
        """Record this version as a dependency of the active computation."""
        FRAME.get().record(self, self._revision)

    def _advance(self) -> None:
        self._revision += 1
        _runtime.bump_epoch()

    @override
    def dependencies(self) -> tuple[_ReactiveSource, ...]:
        return ()

    @override
    def validated_version(self) -> int:
        return self._revision


class Signal(_Version, SubscriptionSource):
    """A version for state stored outside reactive fields, with its own subscribers.

    Call track() when a consumer reads the external state and notify() after it changes.
    For example, operation progress and undo bookkeeping use signals to invalidate
    dependent computations without moving their storage into state() fields.

    Notifications are immediate, even inside a transaction. Rollback cannot undo them;
    use state() for values whose writes should be staged and discarded together.
    """

    __slots__ = ("_reactive_subscribers",)

    def __init__(self) -> None:
        super().__init__()
        self._reactive_subscribers: SubscriberRegistry = {}

    @property
    @override
    def address(self) -> CellAddress:
        return CellAddress(self, "revision")

    track = _Version._track

    def notify(self) -> None:
        """Tell readers that tracked this signal that the state behind it changed."""
        self._advance()
        with _runtime.hold():
            self.address.publish()
