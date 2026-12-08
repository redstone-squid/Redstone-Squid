"""Identity addresses and weak subscriptions for live reactive objects.

Consumers retain subscription handles; sources keep weak references to those
handles so an abandoned consumer is never kept alive by its model.
"""

import logging
import weakref
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol, override

_logger = logging.getLogger(__name__)


type SubscriberRegistry = dict[str, list[weakref.ReferenceType[_Subscription]]]


class SubscriptionSource(Protocol):
    """Provide the registry used to subscribe to named changes on an object."""

    __slots__ = ()

    _reactive_subscribers: SubscriberRegistry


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

    def subscribe(self, callback: Callable[[CellAddress], None]) -> Callable[[], None]:
        """Subscribe until the returned callable is called or released.

        The owner holds the subscription weakly: it ends when the returned callable is
        garbage collected, even if it was never called.
        """
        subscribers = self.owner._reactive_subscribers
        name = self.name
        entries = subscribers.setdefault(name, [])
        subscription = _Subscription(callback)
        reference = weakref.ref(subscription)
        entries.append(reference)

        def unsubscribe() -> None:
            if subscription.active:
                subscription.active = False
                entries.remove(reference)
                if not entries:
                    subscribers.pop(name, None)

        return unsubscribe

    def publish(self) -> None:
        """Notify current subscribers, isolating failures and pruning expired ones."""
        subscribers = self.owner._reactive_subscribers
        entries = subscribers.get(self.name, [])
        for reference in tuple(entries):
            subscription = reference()
            if subscription is None:
                if reference in entries:
                    entries.remove(reference)
            elif subscription.active:
                try:
                    subscription.callback(self)
                except Exception:
                    _logger.exception("reactive subscriber failed for %s", self)
        if not entries:
            subscribers.pop(self.name, None)


@dataclass(eq=False, slots=True, weakref_slot=True)
class _Subscription:
    callback: Callable[[CellAddress], None]
    active: bool = True
